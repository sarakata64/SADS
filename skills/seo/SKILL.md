---
name: seo
description: How to make public web pages findable and correctly shown by search engines.
---

# seo

Applies when the task builds or changes public web pages meant to be found through search engines. Otherwise ignore this skill.

- Every indexable page has a unique title and meta description, exactly one `h1`, a canonical URL, the `lang` attribute, and `hreflang` links between its language versions. In Next.js, use the Metadata API (`metadata` or `generateMetadata`).
- Public content is present in the server-rendered or statically generated HTML, not only after client-side JavaScript; navigation uses real `<a href>` links.
- `robots.txt` and an XML sitemap are generated from the real routes. Private pages (account, admin, dashboards, previews, share links, certificates that are not public) carry `noindex` and stay out of the sitemap. Never make user content indexable unless the owner chose to publish it.
- Clean, stable URLs; a permanent redirect (301 or 308) when a page moves; a canonical link for duplicates.
- Performance counts: watch LCP, INP and CLS; images have width and height, a modern format, and lazy loading below the fold.
- Open Graph and social card tags on pages that people share.
- Structured data in JSON-LD that matches what the page visibly says (Organization, SoftwareApplication or Product, BreadcrumbList); validate its syntax.
- Never invent ratings, reviews, prices, customer names or claims; no hidden text, keyword stuffing or cloaking.
- Before finishing, build the site, check the rendered HTML of the changed pages (title, description, canonical, robots, JSON-LD) and that `robots.txt` and the sitemap respond. Report what you checked; never promise rankings.
