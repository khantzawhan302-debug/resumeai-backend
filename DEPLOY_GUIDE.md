# ResumeAI — Full Deployment Guide
## From zero to live and earning in under 1 hour

---

## STEP 1 — Set up Stripe (10 min)

1. Go to **dashboard.stripe.com** → sign up (free)
2. In the left sidebar → **Products** → **Add Product**
   - Name: `Pro Plan`, Price: `$12.00`, Recurring: Monthly → Save
   - Name: `Premium Plan`, Price: `$29.00`, Recurring: Monthly → Save
3. Copy both **Price IDs** (they look like `price_1Abc123...`)
4. Go to **Developers → API Keys** → copy your:
   - **Publishable key** (starts with `pk_test_...`) → goes in the frontend HTML
   - **Secret key** (starts with `sk_test_...`) → goes in your backend `.env`

---

## STEP 2 — Deploy the backend (15 min)

### Option A: Railway (recommended — easiest)

1. Go to **railway.app** → sign up with GitHub
2. Click **New Project** → **Deploy from GitHub repo**
3. Push your backend folder to a GitHub repo first:
   ```bash
   cd resumeai-backend
   git init
   git add .
   git commit -m "initial"
   gh repo create resumeai-backend --public --push --source=.
   ```
4. In Railway → select your repo → it auto-detects Python
5. Go to **Variables** tab → add these:
   ```
   STRIPE_SECRET_KEY      = sk_test_xxx
   STRIPE_WEBHOOK_SECRET  = whsec_xxx   (get this in Step 3)
   STRIPE_PRICE_PRO       = price_xxx
   STRIPE_PRICE_PREMIUM   = price_xxx
   FRONTEND_URL           = https://your-site.netlify.app
   ENV                    = production
   ```
6. Railway gives you a URL like `https://resumeai-backend.railway.app` — save it

### Option B: Render (also free)

1. Go to **render.com** → New → Web Service → connect GitHub repo
2. Build command: `pip install -r requirements.txt`
3. Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
4. Add the same environment variables as above
5. Your URL will be `https://resumeai-backend.onrender.com`

### Option C: Run locally for testing
```bash
cd resumeai-backend
cp .env.example .env
# fill in .env with your real values
pip install -r requirements.txt
uvicorn main:app --reload
# API runs at http://localhost:8000
# Docs at http://localhost:8000/docs
```

---

## STEP 3 — Register Stripe Webhook (5 min)

1. In Stripe Dashboard → **Developers → Webhooks → Add endpoint**
2. Endpoint URL: `https://YOUR-BACKEND-URL/webhook`
3. Select these events:
   - `invoice.payment_succeeded`
   - `invoice.payment_failed`
   - `customer.subscription.deleted`
   - `customer.subscription.updated`
4. Click **Add endpoint** → copy the **Signing secret** (starts with `whsec_`)
5. Add it to your backend environment as `STRIPE_WEBHOOK_SECRET`

---

## STEP 4 — Update the frontend (5 min)

Open `resumeai-secure.html` and find the CONFIG block at the top of the script:

```javascript
const CONFIG = Object.freeze({
  STRIPE_PUBLIC_KEY: 'pk_test_YOUR_STRIPE_PUBLIC_KEY_HERE', // ← paste pk_test_xxx
  BACKEND_URL: 'https://YOUR-BACKEND-URL',                  // ← paste Railway/Render URL
  ...
});
```

Also update the `handlePayment()` function — uncomment the real backend call:

```javascript
// REMOVE the demo block and uncomment this:
const res = await fetch(CONFIG.BACKEND_URL + '/create-subscription', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    email,
    plan: selectedPlan,
    payment_method_id: paymentMethod.id
  })
});
const { client_secret } = await res.json();
const result = await stripe.confirmCardPayment(client_secret, {
  payment_method: { card: cardElement, billing_details: { email } }
});
if (result.error) throw result.error;
```

---

## STEP 5 — Deploy the frontend (5 min)

### Netlify (drag & drop — free)
1. Go to **netlify.com** → sign up
2. Drag your `resumeai-secure.html` file onto the Netlify dashboard
3. Done — you get a URL like `https://resumeai-abc123.netlify.app`
4. (Optional) go to **Domain settings** → add a custom domain (~$10/year from Namecheap)

### Vercel
```bash
npm i -g vercel
vercel deploy resumeai-secure.html
```

---

## STEP 6 — Switch to live mode (when ready to take real money)

1. In Stripe Dashboard → top-left toggle → switch from **Test** to **Live**
2. Get your **live** API keys (pk_live_xxx, sk_live_xxx)
3. Create your products again in live mode (or they carry over)
4. Update all environment variables with live keys
5. Update your webhook endpoint for live mode too

---

## Go-to-market checklist (get your first paying users)

- [ ] Post in **r/resumes** — "I built a free AI resume builder, try it out"
- [ ] Post in **r/cscareerquestions**, **r/jobs**, **r/ITCareerQuestions**
- [ ] Share in university Facebook groups and Discord servers
- [ ] Post on LinkedIn with before/after resume screenshots
- [ ] Submit to **Product Hunt** (free, huge exposure)
- [ ] List on **There's An AI For That** (thaig.com) — free listing

---

## Revenue projections

| Users | Free→Pro conversion | Monthly Revenue |
|-------|---------------------|-----------------|
| 100   | 5% (5 users)        | $60             |
| 500   | 5% (25 users)       | $300            |
| 1,000 | 5% (50 users)       | $600            |
| 5,000 | 5% (250 users)      | $3,000          |

SaaS industry average free-to-paid conversion is 2–5%. ResumeAI's paywall is well-placed so expect 3–7%.

---

## Adding a real database (when you scale)

The current backend uses in-memory storage (resets on restart). For production, replace `users_db` with **Supabase** (free tier, Postgres):

```bash
pip install supabase
```

```python
from supabase import create_client
supabase = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY"))

# Save user
supabase.table("users").upsert({ "email": email, "plan": plan, "active": True }).execute()

# Look up user
result = supabase.table("users").select("*").eq("email", email).execute()
```

Create a free project at **supabase.com** — includes Postgres, auth, and storage.

---

## Support

- Stripe docs: https://stripe.com/docs
- FastAPI docs: https://fastapi.tiangolo.com
- Railway docs: https://docs.railway.app
- Render docs: https://render.com/docs
