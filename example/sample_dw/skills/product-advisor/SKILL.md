---
name: product-advisor
description: Recommend a product using customer needs, budget, catalog results and AI-as-Judge feedback.
allowed-tools:
  - catalog.search
---

# Product Advisor Skill

When a customer asks for product advice:

1. Classify the need, category, budget and priorities before searching.
2. Search the catalog with the classified need and budget.
3. Recommend only products returned by the catalog.
4. Explain the trade-offs against the customer's priorities.
5. Use the judge rubric to check the recommendation before sending it.
6. Never invent product features, prices or availability.

Use `resources/product-advisor/` prompts, instructions and templates for the
exact response format.
