---
name: nextjs-typescript
description: How to build a Next.js web app in strict TypeScript with Tailwind CSS.
---

# nextjs-typescript

Applies when the project's package.json depends on `next`. Otherwise ignore this skill.

- Follow the router the project already uses (`app/` or `pages/`); a new app uses the App Router. Keep components server-side by default and add `"use client"` only where state, effects or browser APIs are needed.
- TypeScript in strict mode; no `any` and no `@ts-ignore` without a comment saying why. Type API responses from the shared types package or the API's schema instead of retyping them by hand.
- Anything prefixed `NEXT_PUBLIC_` ends up in the browser bundle: never put a secret there. Secrets stay in server code and environment variables.
- Fetch data in server components or route handlers; validate every input a route handler or server action receives.
- Tailwind: use the theme's tokens (colours, spacing, fonts) from the shared configuration or design system; no scattered arbitrary values. Reuse the design system's components before writing new ones.
- Accessibility: semantic elements, labels on form fields, visible focus, keyboard navigation, `alt` on images (`next/image` for content images).
- Text shown to users goes through the project's i18n mechanism when it has one.
- Before finishing run the project's checks: type check (`tsc --noEmit`), lint, tests and `next build`. Report each command and its result.
