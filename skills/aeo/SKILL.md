---
name: aeo
description: "Answer Engine Optimization: how to structure content so search features and voice assistants can quote a direct answer."
---

# aeo

Applies when the task writes or structures public content that answers questions: FAQ, help, documentation, product or pricing pages. Otherwise ignore this skill.

- Start from the questions real users ask (support requests, search terms, the project's documentation); one question per heading, worded as the user would ask it.
- Answer directly in the first one or two sentences under the heading (about 40 to 60 words), then give the detail.
- Use numbered steps for procedures, lists for options and tables for comparisons, in plain HTML.
- Structured data (FAQPage, HowTo, QAPage) only when the page visibly contains exactly that content; keep the JSON-LD in step with the text.
- Name the product and its concepts the same way everywhere and define technical terms in plain words.
- Every answer is true for the product as it is built; values that change (prices, quotas, limits) come from configuration or a single source, not copied by hand, and show when they were last updated.
- Public answers are readable without logging in, without JavaScript and without interaction.
- Never promise a featured snippet, a "position zero" or an answer in a given assistant.
