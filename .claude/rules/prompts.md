---
paths:
  - "backend/src/solantis_mvp/worker/prompts/**"
---

# Solantis prompts

- Every tested prompt file is protected. To change one, copy it to the next version
  (`v{n+1}_...md`), edit the copy, register it in the templates module, and set its
  `*_prompt_version` constant in `worker/config.py`. Ask before creating a new version. Never
  delete old versions.
- Agents know only what they're told. The engineer doesn't know the planner exists. Never
  mention node names, storage, vendors, "user prompt" or "system prompt" in agent text.
- Examples never come from the test datasets (`crm_accounts`, `positions_us_equities`,
  `inventory`, `ml_model_registry`, `rental_listings`, `us_listed_companies`). Vary them, and
  not always from Wikipedia.
- Terms match between the system and user prompts and the structured-output field descriptions.
- An agent never calls the user's data fake, synthetic or invented, and never claims a source
  was tried when it wasn't.
