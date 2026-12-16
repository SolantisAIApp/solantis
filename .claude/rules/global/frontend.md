---
paths:
  - "**/*.tsx"
  - "**/*.jsx"
  - "**/*.css"
  - "**/*.html"
  - "**/*.vue"
  - "**/*.svelte"
---
<!-- Copied from global/rules/frontend.md in solantis-engineering-playbook. Change it there, not here. -->

# Frontend

- Reuse and extend existing components. Search before building. Prefer the project's component
  library to custom builds.
- Shared logic and styles live in shared modules, never as one-off inline definitions.
- Use only the project's design tokens: no one-off colors, spacing or radii.
- Body text is black or white for its theme, never gray.
- Accessible and calm: keyboard focus visible, motion only where it shows what changed, a
  pointer cursor on every button, nothing that distracts.
- Design starts with a mockup, with variants side by side, and a one-page design spec before a
  design pass. The project's design reference is the source of truth.
- UI copy is short, plain and specific. It says what the user can do, in words users would
  search for.
- Frontend tests check usability: what the user sees and can do.
