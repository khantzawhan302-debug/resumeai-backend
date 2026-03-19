"""
ResumeAI Backend — FastAPI + Stripe
====================================
Handles:
  - Stripe subscription checkout (create PaymentIntent / Subscription)
  - Stripe webhooks (payment success, cancellation, renewal)
  - User plan verification (frontend polls this to confirm Pro status)
  - Rate limiting per user/fingerprint
  - CORS locked to your frontend domain
"""

import os
import time
import hmac
import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

import stripe
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr
from dotenv import load_dotenv

# ── Load environment variables ──────────────────────────────────────────────
load_dotenv()

STRIPE_SECRET_KEY      = os.getenv("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET  = os.getenv("STRIPE_WEBHOOK_SECRET")
FRONTEND_URL           = os.getenv("FRONTEND_URL", "http://localhost:3000")
PORT                   = int(os.getenv("PORT", 8000))

# Stripe Price IDs — create these in your Stripe dashboard
# Dashboard → Products → Add Product → Add Price (recurring)
PRICE_IDS = {
    "pro":     os.getenv("STRIPE_PRICE_PRO",     "price_pro_monthly_id_here"),
    "premium": os.getenv("STRIPE_PRICE_PREMIUM", "price_premium_monthly_id_here"),
}

stripe.api_key = STRIPE_SECRET_KEY

# ── App setup ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="ResumeAI API",
    description="Backend for ResumeAI — handles payments and subscriptions",
    version="1.0.0",
    docs_url="/docs" if os.getenv("ENV") != "production" else None,  # hide docs in prod
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_URL, "http://localhost:3000"],  # lock to your domain
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)

# ── In-memory DB (replace with real DB like Supabase/Postgres in production) ─
# Structure: { email: { plan, stripe_customer_id, stripe_subscription_id, active, created_at } }
users_db: dict = {}

# Simple rate limiter — { ip: [timestamp, ...] }
rate_log: dict = {}


# ── Rate limiting helper ─────────────────────────────────────────────────────
def check_rate_limit(ip: str, max_calls: int = 10, window_seconds: int = 60):
    now = time.time()
    history = rate_log.get(ip, [])
    # keep only calls within window
    history = [t for t in history if now - t < window_seconds]
    if len(history) >= max_calls:
        raise HTTPException(status_code=429, detail="Too many requests. Please wait.")
    history.append(now)
    rate_log[ip] = history


# ── Request/Response models ──────────────────────────────────────────────────
class CreateSubscriptionRequest(BaseModel):
    email: EmailStr
    plan: str          # "pro" or "premium"
    payment_method_id: str   # from Stripe.js (pm_xxx)

class VerifyUserRequest(BaseModel):
    email: EmailStr

class CancelSubscriptionRequest(BaseModel):
    email: EmailStr


# ── HEALTH CHECK ─────────────────────────────────────────────────────────────
@app.get("/")
def root():
    return {"status": "ok", "service": "ResumeAI API", "version": "1.0.0"}

@app.get("/health")
def health():
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


# ── CREATE SUBSCRIPTION ──────────────────────────────────────────────────────
@app.post("/create-subscription")
async def create_subscription(body: CreateSubscriptionRequest, request: Request):
    """
    Called by frontend when user submits payment form.
    Creates a Stripe Customer + Subscription and returns client_secret
    for frontend to confirm the payment with Stripe.js.
    """
    ip = request.client.host
    check_rate_limit(ip, max_calls=5, window_seconds=60)

    if body.plan not in PRICE_IDS:
        raise HTTPException(status_code=400, detail="Invalid plan selected.")

    price_id = PRICE_IDS[body.plan]

    try:
        # Check if customer already exists
        existing = users_db.get(body.email)
        if existing and existing.get("stripe_customer_id"):
            customer_id = existing["stripe_customer_id"]
            # Attach new payment method to existing customer
            stripe.PaymentMethod.attach(body.payment_method_id, customer=customer_id)
            stripe.Customer.modify(customer_id, invoice_settings={"default_payment_method": body.payment_method_id})
        else:
            # Create new Stripe customer
            customer = stripe.Customer.create(
                email=body.email,
                payment_method=body.payment_method_id,
                invoice_settings={"default_payment_method": body.payment_method_id},
            )
            customer_id = customer.id

        # Create the subscription
        subscription = stripe.Subscription.create(
            customer=customer_id,
            items=[{"price": price_id}],
            payment_behavior="default_incomplete",  # requires confirmation
            expand=["latest_invoice.payment_intent"],
        )

        # Store pending user in DB
        users_db[body.email] = {
            "email": body.email,
            "plan": body.plan,
            "stripe_customer_id": customer_id,
            "stripe_subscription_id": subscription.id,
            "active": False,  # becomes True after webhook confirms payment
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        # Return client_secret so frontend can confirm payment
        client_secret = subscription.latest_invoice.payment_intent.client_secret

        return {
            "client_secret": client_secret,
            "subscription_id": subscription.id,
            "customer_id": customer_id,
        }

    except stripe.error.CardError as e:
        raise HTTPException(status_code=402, detail=str(e.user_message))
    except stripe.error.StripeError as e:
        raise HTTPException(status_code=500, detail=f"Payment error: {str(e)}")


# ── VERIFY USER PLAN ─────────────────────────────────────────────────────────
@app.post("/verify-user")
async def verify_user(body: VerifyUserRequest, request: Request):
    """
    Frontend calls this on load to check if a user has an active paid plan.
    Returns plan info so the frontend can unlock Pro features.
    """
    ip = request.client.host
    check_rate_limit(ip, max_calls=20, window_seconds=60)

    user = users_db.get(body.email)
    if not user or not user.get("active"):
        return {"active": False, "plan": None}

    return {
        "active": True,
        "plan": user["plan"],
        "email": user["email"],
        "since": user.get("created_at"),
    }


# ── CANCEL SUBSCRIPTION ───────────────────────────────────────────────────────
@app.post("/cancel-subscription")
async def cancel_subscription(body: CancelSubscriptionRequest, request: Request):
    """
    Cancels a user's subscription at period end (they keep access until billing date).
    """
    ip = request.client.host
    check_rate_limit(ip, max_calls=3, window_seconds=60)

    user = users_db.get(body.email)
    if not user or not user.get("stripe_subscription_id"):
        raise HTTPException(status_code=404, detail="No active subscription found.")

    try:
        stripe.Subscription.modify(
            user["stripe_subscription_id"],
            cancel_at_period_end=True
        )
        return {"message": "Subscription will cancel at end of billing period."}
    except stripe.error.StripeError as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── STRIPE WEBHOOK ────────────────────────────────────────────────────────────
@app.post("/webhook")
async def stripe_webhook(request: Request, stripe_signature: Optional[str] = Header(None)):
    """
    Stripe sends events here for:
      - invoice.payment_succeeded  → activate user
      - invoice.payment_failed     → deactivate / notify user
      - customer.subscription.deleted → remove access
      - invoice.upcoming           → (optional) send renewal reminder
    
    IMPORTANT: Register this URL in your Stripe Dashboard:
    Dashboard → Developers → Webhooks → Add endpoint
    URL: https://your-backend.com/webhook
    Events: invoice.payment_succeeded, invoice.payment_failed,
            customer.subscription.deleted, customer.subscription.updated
    """
    payload = await request.body()

    # Verify the webhook signature — CRITICAL for security
    # This ensures the request is genuinely from Stripe, not a fake
    try:
        event = stripe.Webhook.construct_event(
            payload, stripe_signature, STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid payload")
    except stripe.error.SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Invalid signature — possible forgery attempt")

    event_type = event["type"]
    data = event["data"]["object"]

    print(f"[Webhook] Received: {event_type}")

    # ── Payment succeeded → activate Pro ────────────────────────────────────
    if event_type == "invoice.payment_succeeded":
        customer_id = data.get("customer")
        subscription_id = data.get("subscription")

        # Find user by customer ID
        user = _find_user_by_customer(customer_id)
        if user:
            user["active"] = True
            user["stripe_subscription_id"] = subscription_id
            print(f"[Webhook] Activated: {user['email']} on {user['plan']}")
        else:
            # New customer — look up from Stripe and create record
            try:
                customer = stripe.Customer.retrieve(customer_id)
                email = customer.email
                if email:
                    # Find their plan from subscription
                    sub = stripe.Subscription.retrieve(subscription_id)
                    price_id = sub["items"]["data"][0]["price"]["id"]
                    plan = _plan_from_price(price_id)
                    users_db[email] = {
                        "email": email,
                        "plan": plan,
                        "stripe_customer_id": customer_id,
                        "stripe_subscription_id": subscription_id,
                        "active": True,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                    print(f"[Webhook] New user activated: {email} on {plan}")
            except Exception as e:
                print(f"[Webhook] Error retrieving customer: {e}")

    # ── Payment failed → deactivate ─────────────────────────────────────────
    elif event_type == "invoice.payment_failed":
        customer_id = data.get("customer")
        user = _find_user_by_customer(customer_id)
        if user:
            user["active"] = False
            print(f"[Webhook] Payment failed, deactivated: {user['email']}")
            # TODO: send email notification to user

    # ── Subscription cancelled ───────────────────────────────────────────────
    elif event_type == "customer.subscription.deleted":
        customer_id = data.get("customer")
        user = _find_user_by_customer(customer_id)
        if user:
            user["active"] = False
            user["plan"] = None
            print(f"[Webhook] Subscription deleted: {user['email']}")

    # ── Subscription updated (e.g. plan change) ──────────────────────────────
    elif event_type == "customer.subscription.updated":
        customer_id = data.get("customer")
        user = _find_user_by_customer(customer_id)
        if user:
            price_id = data["items"]["data"][0]["price"]["id"]
            new_plan = _plan_from_price(price_id)
            user["plan"] = new_plan
            user["active"] = data.get("status") == "active"
            print(f"[Webhook] Updated: {user['email']} → {new_plan}")

    return JSONResponse({"received": True})


# ── HELPERS ───────────────────────────────────────────────────────────────────
def _find_user_by_customer(customer_id: str) -> Optional[dict]:
    for user in users_db.values():
        if user.get("stripe_customer_id") == customer_id:
            return user
    return None

def _plan_from_price(price_id: str) -> str:
    for plan, pid in PRICE_IDS.items():
        if pid == price_id:
            return plan
    return "pro"  # default fallback
