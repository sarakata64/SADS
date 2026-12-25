---
name: static-website
description: How to build a fast, accessible static website without a framework.
---

# static-website

Applies only when the project is a plain static website with no framework (no `next`, `react`, `vue` or similar in its manifests). Otherwise ignore this skill and follow the project's framework.

- Plain HTML5, CSS and, only where it adds something, small vanilla JavaScript. No framework, no build step, no external CDN: every asset is served from the repository.
- Every page: `<!doctype html>`, `<html lang="...">`, `<meta charset="utf-8">`, `<meta name="viewport" content="width=device-width, initial-scale=1">`, a unique `<title>` and meta description, exactly one `<h1>`.
- Semantic structure: `header`, `nav`, `main`, `footer`; headings in order; lists for menus.
- Accessibility: every image has an `alt` (empty for decoration), form fields have labels, visible focus, colour contrast at least 4.5:1, the menu works with the keyboard.
- Responsive with CSS (flexbox or grid, relative units, media queries); test the layout at 360 px and 1280 px wide.
- One shared stylesheet; CSS custom properties for colours and spacing.
- Relative links between pages; every local link and asset must exist.
- Forms on a static site have no backend: use a `mailto:` action or describe the limitation; never invent a server endpoint.
- Run the project's site check gate before finishing and report its output.
