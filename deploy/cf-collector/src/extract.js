/**
 * Deterministic normalization, commercial proposition extraction, and
 * consequential change classification for high-consequence policy & regulatory feeds.
 */

export function normalizeDocument(rawText, contentType = "") {
  const lowerCt = (contentType || "").toLowerCase();
  if (lowerCt.includes("xml") || lowerCt.includes("rss") || rawText.trimStart().startsWith("<?xml")) {
    return normalizeXmlFeed(rawText);
  }
  // Strip script, style, noscript, svg, html comments, and tags deterministically
  let text = rawText
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, " ")
    .replace(/<noscript\b[^>]*>[\s\S]*?<\/noscript>/gi, " ")
    .replace(/<svg\b[^>]*>[\s\S]*?<\/svg>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&quot;/gi, '"')
    .replace(/\s+/g, " ")
    .trim();
  return text;
}

function normalizeXmlFeed(xmlText) {
  const items = [];
  const itemRe = /<(item|entry)\b[^>]*>([\s\S]*?)<\/\1>/gi;
  let m;
  while ((m = itemRe.exec(xmlText)) !== null && items.length < 25) {
    const block = m[2];
    const title = ((block.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || "")
      .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
      .replace(/<[^>]+>/g, "")
      .replace(/\s+/g, " ")
      .trim();
    const pubDate = ((block.match(/<(pubDate|updated|published)[^>]*>([\s\S]*?)<\/\1>/i) || [])[2] || "")
      .replace(/\s+/g, " ")
      .trim();
    if (title) items.push(`${pubDate ? pubDate + " | " : ""}${title}`);
  }
  if (items.length > 0) return items.join("\n");
  return xmlText.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

function uniqueMatches(text, regex, maxItems = 12) {
  const seen = new Set();
  const out = [];
  let m;
  const re = new RegExp(regex.source, regex.flags.includes("g") ? regex.flags : regex.flags + "g");
  while ((m = re.exec(text)) !== null && out.length < maxItems) {
    const val = (m[0] || "").replace(/\s+/g, " ").trim();
    const key = val.toLowerCase();
    if (val && !seen.has(key)) {
      seen.add(key);
      out.push(val);
    }
  }
  return out.sort();
}

export function extractPropositions(normText, target) {
  const lower = normText.toLowerCase();
  const isFeed = target.category === "regulatory_enforcement";

  const statedDates = uniqueMatches(
    normText,
    /(?:last\s+updated|effective\s+(?:date|as\s+of)|updated\s+on)[:\s]+[A-Za-z]{3,9}\s+\d{1,2},?\s+20\d{2}/i,
    4,
  );

  const feeRates = uniqueMatches(
    normText,
    /\b\d+(?:\.\d{1,2})?%\s*\+\s*\$?\d+(?:\.\d{2})?|\$\d+(?:\.\d{2})?\s*(?:per\s+(?:dispute|chargeback|transaction|month))/i,
    12,
  );

  const refundWindows = uniqueMatches(
    normText,
    /\b(?:\d{1,3}\s*(?:calendar\s+|business\s+)?days?\s+(?:refund|return|dispute|chargeback)|no\s+refunds?|all\s+sales\s+(?:are\s+)?final|non-?refundable)\b/i,
    8,
  );

  const reserveClauses = uniqueMatches(
    normText,
    /\b(?:rolling\s+reserve|fixed\s+reserve|reserve\s+account|withhold\s+(?:payouts?|settlement|funds)|hold\s+funds\s+for\s+up\s+to\s+\d+\s+days)\b/i,
    8,
  );

  const sponsorBanks = uniqueMatches(
    normText,
    /\b(?:Choice\s+Financial|Column\s+N\.?A\.?|Evolve\s+Bank|Sutton\s+Bank|Cross\s+River\s+Bank|Wells\s+Fargo|Fifth\s+Third|Celtic\s+Bank|Pathward|Coastal\s+Community\s+Bank|Community\s+Federal\s+Savings\s+Bank)\b/i,
    10,
  );

  const prohibitedSignals = uniqueMatches(
    normText,
    /\b(?:adult\s+content|gambling|cryptocurrency|virtual\s+currency|cannabis|cbd|firearms|gift\s+cards?|stored\s+value|money\s+transmission|multi-?level\s+marketing|telemarketing|counterfeit|pharmaceuticals|tobacco|vaping|nutraceuticals|high-?risk)\b/i,
    18,
  );

  const deprecationSignals = uniqueMatches(
    normText,
    /\b(?:deprecat(?:ed|ion)|discontinu(?:ed|ation)|sunset(?:ting)?|end\s+of\s+life|no\s+longer\s+supported)\b/i,
    8,
  );

  const enforcementHeadlines = isFeed
    ? normText.split("\n").map((l) => l.trim()).filter(Boolean).slice(0, 10)
    : [];

  return {
    extractor_version: "estcheck-cf-extractor-1.0",
    category: target.category,
    surface_type: target.surface_type,
    stated_effective_dates: statedDates,
    fee_and_dispute_rates: feeRates,
    refund_and_dispute_windows: refundWindows,
    reserve_and_hold_clauses: reserveClauses,
    sponsor_bank_mentions: sponsorBanks,
    prohibited_category_signals: prohibitedSignals,
    deprecation_signals: deprecationSignals,
    enforcement_headlines: enforcementHeadlines,
    has_substantive_signals:
      feeRates.length > 0 ||
      refundWindows.length > 0 ||
      reserveClauses.length > 0 ||
      sponsorBanks.length > 0 ||
      prohibitedSignals.length > 0 ||
      enforcementHeadlines.length > 0 ||
      statedDates.length > 0,
    char_length: normText.length,
    // Keep boolean flags only; never infer factual truth
    mentions_arbitration: lower.includes("arbitration"),
    mentions_indemnification: lower.includes("indemnif"),
  };
}

export function classifyChange(prevProps, nextProps, target) {
  const diff = {};
  const consequentialKeys = [
    "fee_and_dispute_rates",
    "refund_and_dispute_windows",
    "reserve_and_hold_clauses",
    "sponsor_bank_mentions",
    "prohibited_category_signals",
    "deprecation_signals",
    "enforcement_headlines",
    "stated_effective_dates",
  ];

  let consequential = false;
  const changedFields = [];

  for (const key of consequentialKeys) {
    const a = new Set(prevProps[key] || []);
    const b = new Set(nextProps[key] || []);
    const added = [...b].filter((x) => !a.has(x));
    const removed = [...a].filter((x) => !b.has(x));
    if (added.length > 0 || removed.length > 0) {
      diff[key] = { added, removed };
      changedFields.push(key);
      consequential = true;
    }
  }

  if (consequential) {
    return {
      change_class: target.category,
      consequential: 1,
      summary: `Consequential ${target.category} proposition change on ${target.domain} (${changedFields.join(", ")})`,
      diff,
      commercial_consequence: target.commercial_rationale,
    };
  }

  return {
    change_class: "informational_text_change",
    consequential: 0,
    summary: `Normalized text changed on ${target.domain} (${target.surface_type}) without tracked commercial proposition change`,
    diff: { char_length_before: prevProps.char_length, char_length_after: nextProps.char_length },
    commercial_consequence: "Informational formatting or copy change; no tracked commercial proposition moved.",
  };
}
