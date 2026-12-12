---
paths:
  - ".github/workflows/**"
  - "backend/Makefile"
---

# Solantis CI and deploy workflows

- Staging and prod deploy workflows stay separate. Staging scales up, tests and scales down. Prod
  scales on usage. Only the test logic is shared.
- Use waiters (`aws ecs wait services-stable`) instead of fixed `sleep` calls.
- Prod deploys are manual (`workflow_dispatch`), from `main` only, and run by the owner.
- Prod workers scale to zero, so prod checks verify the registered task definition, never
  `running > 0`.
- No account ids, subnet ids or other infra ids in workflow or Makefile text. Read them from
  env files or secrets.
- A new env var goes into `.env.example`, the CI workflows and the ECS task definitions in
  staging and prod. The owner updates the task definitions.
