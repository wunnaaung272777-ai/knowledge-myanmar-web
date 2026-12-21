# ခေါင်းစဉ်ပေးရုံနဲ့ မြန်မာ Knowledge Video

ခေါင်းစဉ်တစ်ခုပေးလိုက်တာနဲ့ —

1. အကြောင်းအရာကို ရှာဖွေပြီး **မြန်မာ script** ရေးပေးတယ်
2. အကြောင်းအရာနဲ့ လိုက်မယ့် **ပုံ / stock video** တွေ ထည့်ပေးတယ်
3. **မြန်မာအသံ** (သီဟ / နီလာ) နဲ့ ပြောပေးတယ်
4. **မြန်မာ subtitle** ကို video ထဲ ထည့်ပေးပြီး MP4 ထုတ်ပေးတယ်

## Run လုပ်နည်း

လိုအပ်တာ: Python 3.10+ နဲ့ **ffmpeg** (https://ffmpeg.org/download.html)

```bash
cd knowledge-myanmar-web
python -m venv .venv
# Windows:  .venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

ပြီးရင် browser မှာ **http://127.0.0.1:5000** ဖွင့်ပြီး ခေါင်းစဉ်ထည့်၊
အရှည် / အသံ / အချိုး ရွေးပြီး “Knowledge Video ထုတ်မယ်” နှိပ်ပါ။
ပြီးသွားရင် video ကို ကြည့်လို့ရပြီး MP4, subtitle (.srt), script, sources
တွေ download လုပ်လို့ရပါတယ်။

## ဘယ်လို အလုပ်လုပ်လဲ

| အဆင့် | Key မရှိရင် (free) | Key ရှိရင် (ပိုကောင်း) |
|---|---|---|
| Script | Wikipedia ရှာဖွေ + မြန်မာဘာသာပြန် | `OPENAI_API_KEY` — AI က မြန်မာ script ကိုယ်တိုင်ရေး |
| ပုံ / Video | Wikimedia Commons ပုံတွေ (Ken Burns zoom) | `PEXELS_API_KEY` — scene တိုင်း stock video |
| အသံ | edge-tts မြန်မာအသံ သီဟ/နီလာ (မရရင် Google gTTS fallback) | — |

Key တွေ ထည့်ချင်ရင် `.env.example` ကို `.env` လို့ copy လုပ်ပြီး ဖြည့်ပါ။
ကိုယ်ပိုင် မြန်မာ script ရှိရင် web form ထဲမှာ တိုက်ရိုက်ထည့်လို့လည်း ရပါတယ်။

## File တွေ

- `app.py` — Flask web server + job API
- `pipeline.py` — script / visuals / voice / render pipeline အကုန်
- `templates/index.html` — Burmese UI
- `jobs/<id>/` — ထုတ်ပြီးသား video, srt, script, sources

## မှတ်ချက်

- Subtitle font အတွက် **Noto Sans Myanmar** လိုပါတယ်။ Linux မှာ
  `fonts-noto` package၊ Windows/Mac မှာ Google Fonts ကနေ install လုပ်ပါ။
  Font path မတူရင် `pipeline.py` ထဲက `MYANMAR_FONT` ကို ပြင်ပါ။
- **Online တင်ချင်ရင် `DEPLOY.md` ကို ကြည့်ပါ** — Dockerfile, Render
  Blueprint (`render.yaml`), docker-compose အကုန် အသင့်ပါပါတယ်။
  Password login, job queue limit, rate limit, file cleanup ပါပြီးသားပါ။
- ပုံတွေရဲ့ မူရင်း link တွေကို `sources.txt` မှာ သိမ်းထားပါတယ်။
  တင်တဲ့အခါ credit ပေးဖို့ မမေ့ပါနဲ့။
