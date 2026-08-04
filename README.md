# WhatsApp AI Agent

Frappe v15 custom app that replaces external workflow engines for WhatsApp Business messaging.

## Features

- Meta WhatsApp Cloud API webhook (verify + receive)
- Background RQ processing with OpenRouter AI replies
- Human takeover mode with live Desk chat (`whatsapp-chat`)
- Realtime updates via `frappe.publish_realtime`

## Webhook URL

```
https://agentwhat.cynktrontech.com/api/method/whatsapp_ai_agent.api.webhook.handle_webhook
```

## Setup

1. Install and migrate:

```bash
cd /home/harry/frappe-bench-version-15
bench --site agentwhat.cynktrontech.com install-app whatsapp_ai_agent
bench --site agentwhat.cynktrontech.com migrate
bench build --app whatsapp_ai_agent
bench restart
```

2. Open **WhatsApp Settings** and configure:
   - Phone Number ID
   - Meta Permanent Access Token
   - Verify Token (same value as Meta webhook verify token)
   - OpenRouter API Key
   - AI Model / System Prompt

3. In Meta Developer Console → WhatsApp → Configuration:
   - Callback URL: the webhook URL above
   - Verify Token: same as Settings
   - Subscribe to `messages`

4. Ensure background workers are running (`bench worker` / production supervisor).

5. Open Desk → **WhatsApp AI Agent** workspace → **WhatsApp Chat**.
