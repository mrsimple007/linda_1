# OpenRouter free models in Linda (optional)

1. Put the keys in `.env` yourself (never in chat or in git): `OPENROUTER_API_KEY`, `OPENROUTER_API_KEY_2`, …
2. Pick model ids that end in `:free` from https://openrouter.ai/models?q=free (the list changes; Linda's code
   never guesses them).
3. Add one line per key under `providers:` in `config.yaml`, after the Gemini lines:

```yaml
  - {name: openrouter-1, base_url: "https://openrouter.ai/api/v1", key_env: OPENROUTER_API_KEY,   model: "<model-id>:free"}
  - {name: openrouter-2, base_url: "https://openrouter.ai/api/v1", key_env: OPENROUTER_API_KEY_2, model: "<model-id>:free"}
```

4. Restart the bot, then `/eval models` to see how they score on your test set, and `✅ Use this order` to let the
   reader try the best one first.

Limits: free models allow about 20 requests a minute and 50 a day per **account** without credits (1,000 a day after
a one-time $10 purchase); keys of one account share them. A provider without its key in `.env` stays off.
Check https://openrouter.ai/docs/api/reference/limits for the current numbers.
