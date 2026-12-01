/**
 * Interest areas shown in the picker. `words` feed the client-side Interest meter
 * (server tagging lives in scripts/demo_catalog.py DOMAIN_TITLE / DOMAIN_BODY — keep them aligned).
 * `mission` marks the mission-driven sectors the private board pre-selects as interests.
 */
export const DOMAINS = [
  { key: "software", label: "Software / engineering", words: ["software", "platform", "engineer", "devops", "api", "backend", "frontend", "full stack"] },
  { key: "security", label: "Cybersecurity", words: ["security", "cyber", "threat", "vulnerability", "soc", "zero trust", "incident"] },
  { key: "data", label: "Data / analytics / ML", words: ["data", "analytics", "machine learning", "sql", "pipeline"] },
  { key: "product", label: "Product management", words: ["product manager", "product management", "roadmap", "product owner"] },
  { key: "design", label: "Design / UX research", words: ["design", "ux", "research", "figma", "prototype"] },
  { key: "ops", label: "Operations / program", words: ["operations", "program manager", "project manager", "implementation", "customer success"] },
  { key: "support", label: "Customer support", words: ["support", "customer service", "help desk", "service desk"] },
  { key: "sales", label: "Sales & growth", words: ["sales", "account executive", "business development", "solutions engineer", "growth"] },
  { key: "marketing", label: "Marketing & comms", words: ["marketing", "copywriter", "brand", "communications", "content"] },
  { key: "finance", label: "Finance & accounting", words: ["finance", "accounting", "fintech", "payments", "audit", "treasury"] },
  { key: "people", label: "People / HR / recruiting", words: ["recruiter", "talent", "human resources", "people operations"] },
  { key: "policy", label: "Policy / legal / compliance", words: ["public policy", "compliance", "regulatory", "legal counsel", "advocacy"], mission: true },
  { key: "public", label: "Public sector / nonprofit", words: ["civic", "government", "nonprofit", "public sector", "municipal", "federal"], mission: true },
  { key: "climate", label: "Climate & energy", words: ["climate", "solar", "energy", "grid", "battery", "renewable", "sustainability"], mission: true },
  { key: "health", label: "Healthcare", words: ["healthcare", "clinical", "patient", "hospital", "medical", "hipaa"], mission: true },
  { key: "education", label: "Education", words: ["edtech", "curriculum", "teacher", "higher education", "instructional", "k-12"], mission: true },
  { key: "science", label: "Science & biotech", words: ["scientist", "biotech", "laboratory", "genomic", "biolog", "chemist"] },
  { key: "hardware", label: "Hardware & manufacturing", words: ["hardware", "mechanical", "electrical", "manufacturing", "firmware", "robotics", "embedded"] },
  { key: "media", label: "Media & creative", words: ["journalist", "editor", "video", "podcast", "creative", "game"] },
  { key: "consumer", label: "Retail & consumer", words: ["retail", "e-commerce", "ecommerce", "shopify", "consumer", "hospitality"] },
];
