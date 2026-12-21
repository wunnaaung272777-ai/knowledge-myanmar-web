# Online တင်နည်း (Deploy Guide)

ဒီ app က video render လုပ်ရတာမို့ CPU လိုပါတယ်။ ၁ မိနစ် video တစ်ပုဒ်ကို
server CPU အပေါ် မူတည်ပြီး ၁–၄ မိနစ်ခန့် ကြာနိုင်ပါတယ်။ Free tier တွေက
အိပ်ပျော်တာ/နှေးတာ ရှိတတ်လို့ တကယ်သုံးမယ်ဆို အနည်းဆုံး **1–2 vCPU,
2 GB RAM** ရှိတဲ့ plan ကို အကြံပြုပါတယ်။

အရင်ဆုံး code ကို **GitHub repo** တစ်ခုအဖြစ် တင်ထားပါ
(`.env` နဲ့ `jobs/` ကို မတင်ပါနဲ့ — `.gitignore` မှာ ဖယ်ထားပြီးသားပါ)။

---

## နည်း ၁ — Render.com (အလွယ်ဆုံး)

1. https://render.com မှာ account ဖွင့်ပြီး GitHub ချိတ်ပါ
2. **New → Blueprint** ကို နှိပ်ပြီး ဒီ repo ကို ရွေးပါ
   (`render.yaml` ကို အလိုအလျောက် ဖတ်ပြီး Docker နဲ့ build လုပ်ပေးပါမယ်)
3. Plan ကို **Starter** (သို့မဟုတ် ပိုကြီးတာ) ရွေးပြီး Apply လုပ်ပါ
4. Build ပြီးရင် `https://knowledge-myanmar-web-xxxx.onrender.com` ဆိုတဲ့
   link ရပါမယ်
5. Login password ကို Render dashboard → service → **Environment** ထဲက
   `APP_PASSWORD` မှာ ကြည့်ပါ (ကိုယ်ပိုင် password နဲ့ ပြောင်းထားလို့လည်း ရပါတယ်)
6. လိုချင်ရင် အဲဒီနေရာမှာပဲ `OPENAI_API_KEY` / `PEXELS_API_KEY` ထည့်ပါ

## နည်း ၂ — Railway.app

1. https://railway.app မှာ **New Project → Deploy from GitHub repo**
2. ဒီ repo ကို ရွေးပါ — `Dockerfile` ကို တွေ့ပြီး အလိုအလျောက် build လုပ်ပါမယ်
3. **Variables** ထဲမှာ ဒါတွေ ထည့်ပါ:
   - `APP_PASSWORD` = ကိုယ်ပိုင် password
   - `SECRET_KEY` = ရှည်တဲ့ random စာသား
   - `COOKIE_SECURE` = `1`
   - (optional) `OPENAI_API_KEY`, `PEXELS_API_KEY`
4. **Settings → Networking → Generate Domain** နဲ့ public link ထုတ်ပါ

## နည်း ၃ — ကိုယ်ပိုင် VPS (Docker)

```bash
git clone <your-repo>
cd knowledge-myanmar-web
# docker-compose.yml ထဲက APP_PASSWORD နဲ့ SECRET_KEY ကို အရင် ပြောင်းပါ
docker compose up -d --build
```

`http://<server-ip>:5000` မှာ ဖွင့်လို့ရပါပြီ။ Domain + HTTPS လိုချင်ရင်
အရှေ့မှာ Caddy ထားပါ (အလိုအလျောက် HTTPS ရပါတယ်):

```
# /etc/caddy/Caddyfile
knowledge.example.com {
    reverse_proxy localhost:5000
}
```

HTTPS သုံးရင် `docker-compose.yml` မှာ `COOKIE_SECURE: "1"` ထပ်ထည့်ပါ။

---

## Environment variables

| Variable | အဓိပ္ပာယ် |
|---|---|
| `APP_PASSWORD` | Login password (online ဆို မဖြစ်မနေ ထည့်ပါ) |
| `SECRET_KEY` | Session key (ရှည်တဲ့ random စာသား) |
| `COOKIE_SECURE` | HTTPS နောက်မှာဆို `1` |
| `OPENAI_API_KEY` | (optional) AI script ပိုကောင်းအောင် |
| `PEXELS_API_KEY` | (optional) ပုံအစား stock video သုံးဖို့ |
| `MAX_CONCURRENT_JOBS` | တပြိုင်တည်း render လုပ်မယ့် အရေအတွက် (default 1) |
| `MAX_JOBS_PER_HOUR` | IP တစ်ခုကို တစ်နာရီ အများဆုံး ပုဒ်ရေ (default 10) |
| `JOB_TTL_HOURS` | ထုတ်ပြီးသား file တွေ ဘယ်နှစ်နာရီ သိမ်းထားမလဲ (default 24) |

## မှတ်ချက်များ

- ထုတ်ပြီးသား video တွေက server disk ပေါ်မှာပဲ ရှိပြီး `JOB_TTL_HOURS`
  ပြည့်ရင် အလိုအလျောက် ဖျက်ပါတယ်။ Download လုပ်ထားဖို့ မမေ့ပါနဲ့။
  Render/Railway မှာ redeploy လုပ်ရင် disk ရှင်းသွားတတ်ပါတယ်။
- လူအများသုံးမယ့် public site လုပ်မယ်ဆို user account စနစ်၊ token/payment
  စနစ်နဲ့ job queue (Celery + Redis) ထပ်ထည့်ဖို့ လိုပါမယ်။ အခုဟာက
  ကိုယ်တိုင်/အဖွဲ့သေးသေး သုံးဖို့ password တစ်ခုတည်းနဲ့ ကာထားတာပါ။
- `/healthz` endpoint ကို platform health check အတွက် ထားထားပါတယ်။
