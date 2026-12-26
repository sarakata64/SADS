---
name: geo
description: "Generative Engine Optimization: how to make public content understood and cited correctly by AI assistants and AI search."
---

# geo

Applies when the task concerns how public content is read, summarised or cited by AI assistants and AI-based search engines. Otherwise ignore this skill.

- A clear entity: the same product and company name everywhere, and on the home or about page one sentence saying what the product is and what it is not. Organization JSON-LD with `sameAs` links to official profiles only.
- Self-contained passages: each section makes sense on its own and names its subject instead of "it", because assistants quote fragments.
- Precise, checkable facts: figures with units and dates, standards named exactly (for example C2PA, RFC 3161, FIPS 204), limits stated honestly, and links to primary sources.
- The content is HTML text, not text inside images or only in PDFs; tables are HTML tables.
- Pages for the questions people ask assistants: what the product does, how it compares with alternatives (factual, dated, without disparaging), pricing, security, privacy.
- Access for AI crawlers (for example GPTBot, ClaudeBot, Google-Extended, PerplexityBot) is a business decision: follow the project's instructions in `robots.txt` and never change those rules unless the task asks for it. An `llms.txt` summary file is optional and not honoured by every assistant; add one only when the task asks.
- Never add hidden text or instructions aimed at AI systems, and never fabricate reviews, statistics, citations or press coverage.
- Never promise that an assistant will cite or recommend the product.
