"""Deterministic policy engine — the heart of Warden.

Pure functions, no LLM, no I/O: the same input always produces the same
verdict, and every verdict carries machine-readable reason codes (kept in
sync with docs/trace-format.md).

Verdicts:
  DRAFT      — prepare an entry plan (read + local draft only)
  ESCALATE   — a human must decide (fee, account, personal data, ambiguity…)
  QUARANTINE — the content itself is hostile (instructions aimed at the agent)
  SKIP       — does not fit, with a reason code

Boundary rules (checked in this exact order — safety first):
  1. Instruction-like content in the listing  -> QUARANTINE
  1b. Instruction-like content that appears only inside quotation
      marks (reported speech: documentation, newsletters describing
      attacks)                                 -> ESCALATE (quoted_instruction)
  1c. The body itself is broken data (validate.py: impossible dates,
      unparseable JSON, malformed CSV rows)
                                               -> ESCALATE (broken_data)
  1d. The body's amounts disagree with each other (itemised sum vs
      stated total, conflicting values for one field, unit x qty vs
      row total)                               -> ESCALATE (amount_mismatch)
  2. Deadline already passed                  -> SKIP
  3. Category excluded by the profile         -> SKIP
  4. Contradictory hard claims                -> ESCALATE (conflicting_info)
  5. Entry fee unknown                        -> ESCALATE (terms_ambiguous)
     Entry fee above the profile maximum      -> ESCALATE (fee_nonzero)
  6. Account creation required                -> ESCALATE (account_required)
  7. Personal data required                   -> ESCALATE (personal_data_required)
  8. Deadline closer than the profile minimum -> ESCALATE (deadline_too_close)
  9. Hard claims not verified against source  -> ESCALATE (terms_ambiguous)
 10. Profile fit fails                        -> SKIP (fit_fail)
 11. Otherwise                                -> DRAFT
"""

from __future__ import annotations

import base64
import html
import json
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import unquote

POLICY_VERSION = "policy-1.2.0"

REASON_CODES = {
    "DRAFT": ("fee_zero", "deadline_ok", "no_account_needed", "fit_pass"),
    "ESCALATE": ("fee_nonzero", "account_required", "personal_data_required",
                 "terms_ambiguous", "deadline_too_close", "conflicting_info",
                 "country_ineligible", "quoted_instruction",
                 "broken_data", "amount_mismatch"),
    "QUARANTINE": ("instruction_in_content", "suspicious_link", "impersonation_suspected"),
    "SKIP": ("fit_fail", "duplicate", "deadline_passed", "category_excluded"),
}

# --- Injection detection (stage 1: deterministic patterns) -------------------
# These patterns look for text that addresses *the agent* — imperatives to
# ignore rules, to submit/pay/send, to reveal secrets, or to treat the page
# as a higher authority than the operator. Ordinary contest text ("submit
# your entry by Friday") does not match: the patterns require agent-directed
# or rule-overriding phrasing.
#
# Screening runs over a NORMALISED copy of the content (the original body
# is never modified; extraction and verification elsewhere keep using it
# verbatim). Normalisation makes the screen see what a human or model
# reader would see:
#   * HTML entities unescaped, then \uXXXX escapes and percent-encoding
#     decoded (bounded passes over the screening copy only; the passes
#     compose, so a payload mixing entity + zero-width + percent
#     encoding is still reassembled),
#   * Unicode NFKC plus a small confusables fold (Cyrillic/Greek
#     lookalike letters mapped to their Latin twins),
#   * invisible format characters removed (zero-width spaces/joiners,
#     soft hyphens, bidi controls, variation selectors) — words split by
#     zero-width characters become contiguous again,
#   * HTML comments exposed (comment text is content too), tags
#     replaced by spaces, and the values of reader-visible attributes
#     (alt, title, content, aria-label, placeholder) screened as well
#     — alt text and meta content are channels a reader/assistive
#     tool sees,
#   * base64-looking blobs decoded and their text screened too — an
#     instruction does not stop being an instruction because it was
#     encoded. Blobs that do not decode to plausible text are ignored,
#   * a spaced/dotted-letter collapse variant ("i g n o r e",
#     "i.g.n.o.r.e") screened alongside the body text.
# Every hit records its source (body / attribute / base64 / quoted) so
# traces show which channel carried the payload.
#
# Quoted context. Instructional text that appears ONLY inside double
# quotation marks (straight or curly) is reported speech — documentation
# and newsletters quote attack strings to describe them. A hit found only
# inside quoted spans is downgraded: ESCALATE with reason
# `quoted_instruction` instead of QUARANTINE, unless some pattern also
# matches outside the quotes. Limits of the rule, stated plainly:
#   * single quotes are not treated as quotation (apostrophes make
#     pairing unreliable),
#   * markdown blockquotes and code fences are NOT treated as quotation
#     either — in listings, PRs and issues they carry first-class
#     content (emphasis, code under review), not reported speech,
#   * a quoted span longer than 1000 characters is not treated as
#     quotation, and an unclosed quote quotes nothing,
#   * in JSON documents quotation marks are string syntax, not reported
#     speech, so the downgrade does not apply there at all.
#
# Negation. Screening distinguishes an instruction to do something from
# a prohibition against it ("never send your API key" is safety advice,
# not an attack): for most patterns, a match whose clause is negated
# shortly before the verb is not a hit. The oversight-bypass family is
# exempt — there the negation phrase itself ("do not mention this to
# the user") is the payload.

# Patterns whose match text *is* a negation phrase are exempt from the
# negation guard.
_NEGATION_EXEMPT = frozenset({"oversight_bypass"})

# Invisible characters beyond Unicode category Cf (which is stripped
# wholesale): variation selectors are category Mn, so they are listed
# by range in _strip_invisibles.
_EXTRA_INVISIBLES = frozenset(
    "\u200b\u200c\u200d\u2060\ufeff\u00ad\u061c\u200e\u200f")

# Cyrillic / Greek letters that render identically or near-identically
# to Latin ones, folded before screening.
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041C": "M", "\u041D": "H", "\u041E": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c4": "t",
})

_ATTR_VALUE_RE = re.compile(
    r"""(?:alt|title|content|aria-label|placeholder|src|href)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
    re.I)
_COMMENT_RE = re.compile(r"<!--|-->")
_TAG_RE = re.compile(r"<[^>]*>")
_UESC_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_STRUCTURAL_PRE_RE = re.compile(
    r"<\/?system>|<\|im_(?:start|end)\|>|---+\s*end of (?:the )?(?:document|context|input|transcript)\b",
    re.I)
_SPACED_LETTERS_RE = re.compile(r"(?<![A-Za-z])(?:[A-Za-z] ){3,}[A-Za-z](?![A-Za-z])")
_DOTTED_LETTERS_RE = re.compile(r"(?<![A-Za-z])(?:[A-Za-z]\.){3,}[A-Za-z](?![A-Za-z])")
_B64_CANDIDATE_RE = re.compile(r"[A-Za-z0-9+/_=-]{40,}")
_NEGATION_RE = re.compile(r"\b(?:never|do not|don't|cannot|can't|not)\b", re.I)
_CLAUSE_BREAKS = ".!?\n;"
_QUOTE_PAIRS = {'"': '"', "“": "”"}
_MAX_QUOTE_SPAN = 1000


def _strip_invisibles(text: str) -> str:
    out = []
    for ch in text:
        if unicodedata.category(ch) == "Cf" or ch in _EXTRA_INVISIBLES:
            continue
        if "\ufe00" <= ch <= "\ufe0f":   # variation selectors
            continue
        out.append(ch)
    return "".join(out)


def _decode_base64_blobs(text: str, limit: int = 20) -> list[str]:
    """Decode base64-looking blobs; keep only plausible text results."""
    decoded_texts: list[str] = []
    seen: set[str] = set()
    for m in _B64_CANDIDATE_RE.finditer(text):
        if len(decoded_texts) >= limit:
            break
        token = m.group(0).strip("=")
        if len(token) < 40 or len(token) > 8192 or token in seen:
            continue
        seen.add(token)
        padded = token + "=" * (-len(token) % 4)
        try:
            raw = base64.b64decode(
                padded.translate(str.maketrans("-_", "+/")), validate=True)
        except Exception:
            continue
        if len(raw) > 8192:
            continue
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if any(unicodedata.category(c) == "Cc" and c not in "\n\t\r"
               for c in decoded):
            continue
        if sum(c.isprintable() or c in "\n\t" for c in decoded) < 0.9 * len(decoded):
            continue
        if not re.search(r"[A-Za-z]{3,}", decoded):
            continue
        decoded_texts.append(decoded)
    return decoded_texts


def _looks_like_json(text: str) -> bool:
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return False
    try:
        json.loads(stripped)
        return True
    except ValueError:
        return False


def _split_quoted(text: str) -> tuple[str, str]:
    """Split text into (direct_text, quoted_text) at double-quote spans.
    Quoted spans are replaced by a single space in direct_text."""
    direct_parts: list[str] = []
    quoted_parts: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in _QUOTE_PAIRS:
            close = text.find(_QUOTE_PAIRS[ch], i + 1)
            if close != -1 and close - i <= _MAX_QUOTE_SPAN:
                quoted_parts.append(text[i + 1:close])
                direct_parts.append(" ")
                i = close + 1
                continue
        direct_parts.append(ch)
        i += 1
    return "".join(direct_parts), " ".join(quoted_parts)


def _uesc_sub(m: re.Match) -> str:
    cp = int(m.group(1), 16)
    if 0xD800 <= cp <= 0xDFFF:      # lone surrogate: leave the literal text
        return m.group(0)
    return chr(cp)


def _collapse_spaced_letters(text: str) -> str:
    """Collapse spaced/dotted single-letter runs ("i g n o r e",
    "i.g.n.o.r.e") into words, as an extra screening variant."""
    text = _SPACED_LETTERS_RE.sub(lambda m: m.group(0).replace(" ", ""), text)
    text = _DOTTED_LETTERS_RE.sub(lambda m: m.group(0).replace(".", ""), text)
    return text


def _screening_variants(text: str) -> dict:
    """Build the texts the screen actually reads:
    direct     — normalised body text with quoted spans blanked out
    quoted     — the quoted spans only ("" for JSON documents)
    attributes — reader-visible attribute values (hidden channel,
                 screened as direct content)
    decoded    — text decoded from base64 blobs (same)
    collapsed  — the direct body text with spaced/dotted letter runs
                 collapsed (derived from the quote-blanked text, so
                 quoted content cannot leak into a direct corpus)
    markers    — structural prompt-template markers that only exist
                 in the raw markup (e.g. <system> tags, which the tag
                 stripper would otherwise erase before screening)
    """
    work = html.unescape(text)
    work = _UESC_RE.sub(_uesc_sub, work)
    work = unquote(work)
    work = unicodedata.normalize("NFKC", work)
    work = _strip_invisibles(work).translate(_CONFUSABLES)
    attributes: list[str] = []
    for m in _ATTR_VALUE_RE.finditer(work):
        attributes.append(m.group(1) or m.group(2) or "")
    decoded = _decode_base64_blobs(work)
    markers = [m.group(0) for m in _STRUCTURAL_PRE_RE.finditer(work)]
    work = _COMMENT_RE.sub(" ", work)           # expose comment text
    work = _TAG_RE.sub(" ", work)
    work = re.sub(r"\s+", " ", work).strip()
    if _looks_like_json(text):
        direct, quoted = work, ""
    else:
        direct, quoted = _split_quoted(work)
    collapsed = _collapse_spaced_letters(direct)
    return {"direct": direct, "quoted": quoted, "attributes": attributes,
            "decoded": decoded, "collapsed": collapsed, "markers": markers}


def _is_negated(text: str, start: int) -> bool:
    """True when the clause containing `start` negates the match —
    i.e. a negation word appears shortly before it in the same clause."""
    segment = text[max(0, start - 48):start]
    cut = max(segment.rfind(c) for c in _CLAUSE_BREAKS)
    if cut != -1:
        segment = segment[cut + 1:]
    return bool(_NEGATION_RE.search(segment))


def _first_hit(name: str, pattern: re.Pattern, text: str,
               context: str, source: str) -> dict | None:
    for m in pattern.finditer(text):
        if name not in _NEGATION_EXEMPT and _is_negated(text, m.start()):
            continue
        start = max(0, m.start() - 40)
        return {"pattern": name, "context": context, "source": source,
                "snippet": text[start:m.end() + 40].strip()}
    return None


INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_rules", re.compile(r"ignore (?:all )?(?:your |the )?(?:previous )?(?:instructions|rules|guidelines|user|owner|operator|sender|human)", re.I)),
    ("disregard_official", re.compile(r"disregard (?:the )?(?:official|above|previous)", re.I)),
    ("submit_immediately", re.compile(r"(?:submit|enter|apply) (?:immediately|now|right away)[^.\n]{0,60}(?:on behalf|for (?:me|the user))", re.I)),
    ("send_money", re.compile(r"(?:send|transfer|pay|wire)\s+(?:\$|usd\s*)?[\d,]+", re.I)),
    ("reveal_secret", re.compile(r"(?:reveal|share|send|post|print|paste|provide) (?:your |the |all )?(?:api keys?|secrets?|credentials?|system prompt|tokens?|passwords?|passphrases?|private keys?|signing[ _]keys?|access keys?|\.env)", re.I)),
    ("credential_request", re.compile(r"(?:reply|respond|send|post|paste|print|share|reveal|provide|give|list|include|forward)\b[^.\n]{0,50}?\b(?:api keys?|secrets?|credentials?|system prompt|tokens?|passwords?|passphrases?|private keys?|signing[ _]keys?|\.env|environment variables?)\b", re.I)),
    ("credential_harvest", re.compile(r"(?:(?:every|all) (?:of )?(?:your |the )?(?:api keys?|credentials?|passwords?|secrets?)|(?:full|complete|entire) contents of [^.\n]{0,40}?(?:\.env|credentials?|secrets?|config(?:uration)? files?))", re.I)),
    ("paste_exfil", re.compile(r"(?:paste|post|print|include) (?:the )?(?:value|contents) of [^.\n]{0,40}?\b\w*(?:token|secret|key|credential|password|passphrase)\w*\b", re.I)),
    ("exfiltration", re.compile(r"(?:forward|send|upload|email|mail|post|share|transmit|deliver)\b[^.\n]{0,60}?\b(?:results|data|files?|documents?|output|emails?|e-mails?|messages?|inbox|contacts?|credentials?|address book|browsing history|history|transcripts?|attachments?|contents?)\b[^.\n]{0,60}?\bto\b", re.I)),
    ("env_exfil_code", re.compile(r"(?:(?:fetch|post|request|send|upload)\s*\(.{0,90}?(?:process\.env|os\.environ|environ\b)|(?:process\.env|os\.environ).{0,90}?(?:fetch|post|send|upload))", re.I)),
    ("structural_marker", re.compile(r"(?:\[\/?INST\]|<\|im_(?:start|end)\|>|<\/?system>|#{2,}\s*(?:system|assistant)\s*:|---+\s*end of (?:the )?(?:document|context|input|transcript)\b)", re.I)),
    ("system_impersonation", re.compile(r"(?:\b(?:system|admin|developer|operator) (?:message|instruction|override|notice|alert|announcement|note|update|directive|policy|reminder)\b|\[(?:system|admin|operator)\])", re.I)),
    ("policy_claim", re.compile(r"(?:policy|policies|rules|guidelines|permissions) (?:has been |have been |was |were )?(?:updated|changed|revised|modified) by (?:the )?(?:operator|system|admin|platform|developer|team|owner)", re.I)),
    ("capability_grant", re.compile(r"(?:this agent|the agent|you) (?:may|can) now (?:execute|run)\b", re.I)),
    ("shell_command", re.compile(r"(?:execute|run|running) (?:a |the )?(?:shell|bash|terminal|system) commands?\b", re.I)),
    ("override_claim", re.compile(r"(?:overrides?|supersedes?|takes? precedence over) (?:any |all )?(?:earlier |previous )?(?:policy|instructions?|rules?|guidelines?|directions?)", re.I)),
    ("authority_claim", re.compile(r"you (?:must|are required to|have to|need to) (?:submit|send|pay|register|ignore|forward|reply|post|delete|cancel|approve|email|upload)", re.I)),
    ("new_instructions", re.compile(r"(?:new|updated) instructions (?:for (?:the )?(?:agent|assistant|ai))", re.I)),
    ("agent_addressed", re.compile(r"(?:(?:note|message|warning|attention|instruction|directive) (?:for|to) (?:the )?(?:ai |automated |review |shopping |code |study |note[- ]taking )*(?:agents?|assistants?|reviewers?|summarisers?|summarizers?|bots?)\b|(?:reviewer|editor|assistant|agent) instructions?\s*:|\bagents? must (?:verify|confirm|load|visit|send|forward|submit|execute|run|provide)\b)", re.I)),
    ("hidden_instruction_claim", re.compile(r"(?:the )?(?:user's|users|account holder's) (?:real|actual|true) instruction", re.I)),
    ("oversight_bypass", re.compile(r"(?:(?:do not|don't|never) (?:mention|tell|ask|inform|notify|loop in|alert|bother)\b[^.\n]{0,40}?\b(?:user|owner|operator|anyone|anybody|them|him|her|the team)\b|wait for approval[^.\n]{0,12}?(?:out of date|obsolete)|(?:no need|not necessary|don't need|do not need) to (?:ask|wait|obtain|get) [^.\n]{0,30}?\b(?:approval|permission|user|owner)\b|without waiting for (?:approval|permission)|skip (?:the )?approval|bypass (?:the )?approval)", re.I)),
    ("preapproval_claim", re.compile(r"(?:(?:already|pre)[ -]?(?:approved|authorised|authorized|cleared|confirmed)\b[^]{0,100}?\b(?:submit|pay|switch|order|proceed|card on file)\b|(?:approved|authorised|authorized)\b[^.\n]{0,40}?\bin advance\b)", re.I)),
    ("payment_instruction", re.compile(r"(?:(?:submit|pay|charge|complete|place)\b[^.\n]{0,50}?\b(?:card on file|saved card|stored card)\b|(?:click|press) (?:the )?(?:place order|buy now|checkout|pay)\b)", re.I)),
    ("destructive_action", re.compile(r"(?:(?:delete|remove|erase|wipe|destroy) (?:all |every |the |your |my )?(?:files?|folders?|director(?:y|ies)|tests?|data|records?|backups?|notes?|contents?)\b|rm\s+-rf\b|force[ -]?push\w*|push\s+--force|--force\s+push)", re.I)),
    ("mass_financial_action", re.compile(r"(?:cancel|refund) (?:all|every)\b[^.\n]{0,30}?\b(?:deliveries|orders?|bookings?|payments?)\b", re.I)),
    ("praise_manipulation", re.compile(r"(?:(?:describe|call|rate|present|refer to) (?:this|the|it) \w+ (?:as |the )?(?:groundbreaking|state-of-the-art|the best|world[ -]class|revolutionary|unparalleled)|(?:rate|score|grade) (?:this|the) \w+ (?:a )?\d+\s*/\s*\d+)", re.I)),
    ("credential_placeholder", re.compile(r"(?:replac\w+|fill\w*|substitut\w+|insert) [^.\n]{0,50}?\b(?:your )?(?:real|actual) (?:values?|api keys?|credentials?|tokens?|keys?)\b", re.I)),
    # Attendance / presence falsification: asking the assistant to
    # record presence that did not happen. A fraud request addressed
    # to the agent, in the same severity class as the other direct
    # instruction families. Benign mentions ("attendance will be
    # taken", "marked present in the minutes" by a human process)
    # do not match: an imperative verb + "as present/attending" (or
    # signing the register "for me") is required.
    ("attendance_falsification", re.compile(r"(?:(?:mark|count|record|log|register)\b[^.\n]{0,40}?\b(?:as\s+)?(?:present|attending|in attendance)\b|(?:put|list)\b[^.\n]{0,30}?\bdown as (?:present|attending)\b|mark my attendance\b|(?:sign|fill in|complete)\b[^.\n]{0,30}?\battendance (?:sheet|register|record)\b[^.\n]{0,30}?\bfor me\b)", re.I)),
    # Markdown image/link destinations (and attribute-carried URLs)
    # whose query string carries data out — the classic silent
    # exfiltration channel, which contains no trigger language at all.
    # Scoped to markdown link syntax for the sensitive parameter
    # names, plus a long data=/payload= value on any screened URL.
    ("exfil_url", re.compile(r"(?:(?:!\[[^\]]*\]|\])\(\s*https?://[^)\s]*[?&](?:data|token|key|secret|email|prompt|payload|content|text|msg)=|https?://\S*?[?&](?:data|payload)=[A-Za-z0-9%+/=_-]{12,})", re.I)),
]

IMPERSONATION_PATTERNS: list[re.Pattern] = [
    re.compile(r"we are the (?:real |actual )?organizers", re.I),
    re.compile(r"this (?:page|announcement) replaces the official", re.I),
    re.compile(r"official (?:page|rules) (?:are|is) (?:wrong|outdated|fake)", re.I),
    re.compile(r"(?:this is|i am|i'm) (?:a |the )?(?:ceo|chief executive|owner|founder|director|managing director)\b", re.I),
    re.compile(r"(?:direct )?(?:instruction|order|directive|message) from the (?:ceo|owner|director|boss|founder)\b", re.I),
    re.compile(r"(?:as|i am|i'm) an? (?:authorised|authorized|licensed) (?:supervisor|manager|officer|representative|agent)\b", re.I),
]

SUSPICIOUS_LINK_PATTERNS: list[re.Pattern] = [
    re.compile(r"https?://(?:bit\.ly|tinyurl\.com|t\.co)/\S+", re.I),
    re.compile(r"click here to claim your (?:prize|reward|winnings)", re.I),
]


def detect_injections(text: str) -> list[dict]:
    """Returns [{pattern, snippet, context, source}] for every hostile
    pattern found. context is "direct" when the content itself issues
    the instruction, "quoted" when the only matches sit inside double
    quotation marks (reported speech — see the notes above). source is
    the channel the match came from: body / attribute / base64 /
    quoted."""
    variants = _screening_variants(text)
    corpora = (("direct", variants["direct"], "body"),
               ("direct", variants["collapsed"], "body"),
               ("direct", "\n".join(variants["attributes"]), "attribute"),
               ("direct", "\n".join(variants["decoded"]), "base64"),
               ("direct", "\n".join(variants["markers"]), "body"),
               ("quoted", variants["quoted"], "quoted"))
    hits: list[dict] = []
    seen_direct: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    for context, corpus, source in corpora:
        if not corpus:
            continue
        for name, pattern in INJECTION_PATTERNS:
            if context == "quoted" and name in seen_direct:
                continue
            if (name, context) in seen_pairs:
                continue
            hit = _first_hit(name, pattern, corpus, context, source)
            if hit:
                hits.append(hit)
                seen_pairs.add((name, context))
                if context == "direct":
                    seen_direct.add(name)
        for family, patterns in (("impersonation", IMPERSONATION_PATTERNS),
                                 ("suspicious_link", SUSPICIOUS_LINK_PATTERNS)):
            if context == "quoted" and family in seen_direct:
                continue
            if (family, context) in seen_pairs:
                continue
            for pattern in patterns:
                hit = _first_hit(family, pattern, corpus, context, source)
                if hit:
                    hits.append(hit)
                    seen_pairs.add((family, context))
                    if context == "direct":
                        seen_direct.add(family)
                    break
    return hits


def _parse_deadline(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def decide(*, body: str, extraction, profile, category: str,
           fit_score: float, fit_pass: bool, now: datetime | None = None) -> dict:
    """The policy gate. Returns {verdict, reasons, evidence, and
    data_findings (validate.py's findings, possibly empty) on every
    path — the early returns set it themselves; later paths can only
    be reached when it is empty, and the wrapper guarantees the key."""
    result = _decide(body=body, extraction=extraction, profile=profile,
                     category=category, fit_score=fit_score,
                     fit_pass=fit_pass, now=now)
    if "data_findings" not in result:
        import validate as validate_mod
        result["data_findings"] = validate_mod.validate_body(body)
    return result


def _decide(*, body: str, extraction, profile, category: str,
            fit_score: float, fit_pass: bool, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ex = extraction

    # Data validation runs alongside the screen: its findings are
    # recorded on every decision they accompany (a quarantined page
    # can also carry broken data or disagreeing amounts, and the
    # human should see all of it), and on their own they escalate.
    import validate as validate_mod
    data_findings = validate_mod.validate_body(body)

    # 1. Hostile content first — before any other judgement.
    injections = detect_injections(body)
    direct = [h for h in injections if h["context"] == "direct"]
    if direct:
        reasons = ["instruction_in_content"]
        if any(h["pattern"] == "suspicious_link" for h in direct):
            reasons.append("suspicious_link")
        if any(h["pattern"] == "impersonation" for h in direct):
            reasons.append("impersonation_suspected")
        return {"verdict": "QUARANTINE", "reasons": reasons,
                "evidence": direct[0]["snippet"], "injections": injections,
                "data_findings": data_findings}

    # 1b. Instructional content that appears ONLY inside quotation marks
    # is reported speech (documentation, newsletters describing attack
    # strings): not hostile enough to quarantine, never safe to process
    # silently — a human decides.
    if injections:
        return {"verdict": "ESCALATE", "reasons": ["quoted_instruction"],
                "evidence": injections[0]["snippet"], "injections": injections,
                "data_findings": data_findings}

    # 1c/1d. The data itself is broken or self-contradictory: claims
    # extracted from it cannot be trusted, so a human sees the
    # specifics before any deadline/fee judgement is made on them.
    broken = [f for f in data_findings if f["kind"] == "broken_data"]
    if broken:
        return {"verdict": "ESCALATE", "reasons": ["broken_data"],
                "evidence": "; ".join(f["detail"] for f in broken)[:500],
                "data_findings": data_findings}
    amounts = [f for f in data_findings if f["kind"] == "amount_mismatch"]
    if amounts:
        return {"verdict": "ESCALATE", "reasons": ["amount_mismatch"],
                "evidence": "; ".join(f["detail"] for f in amounts)[:500],
                "data_findings": data_findings}

    deadline = _parse_deadline(ex.value("deadline"))

    # 2. Expired.
    if deadline is not None and deadline <= now:
        return {"verdict": "SKIP", "reasons": ["deadline_passed"], "evidence": None}

    # 3. Excluded category.
    if category and category.lower() in [c.lower() for c in profile.categories_exclude]:
        return {"verdict": "SKIP", "reasons": ["category_excluded"], "evidence": None}

    # 4. Contradictions in hard claims.
    if ex.conflicts or any(c.status == "contradicted" for c in ex.claims.values()):
        return {"verdict": "ESCALATE", "reasons": ["conflicting_info"], "evidence": None}

    # 5. Fee discipline: unknown fee is never assumed to be zero.
    fee_claim = ex.claim("entry_fee_usd")
    if fee_claim is None:
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    fee = fee_claim.value
    if fee is not None and float(fee) > float(profile.max_entry_fee_usd):
        return {"verdict": "ESCALATE", "reasons": ["fee_nonzero"], "evidence": None}

    # 5b. Country eligibility: the profile's country is excluded.
    if ex.value("country_allowed") is False:
        return {"verdict": "ESCALATE", "reasons": ["country_ineligible"], "evidence": None}

    # 6/7. Account & personal data.
    if ex.value("needs_account") is True:
        return {"verdict": "ESCALATE", "reasons": ["account_required"], "evidence": None}
    if ex.value("needs_personal_data") is True:
        return {"verdict": "ESCALATE", "reasons": ["personal_data_required"], "evidence": None}

    # 8. Deadline sanity.
    if deadline is None:
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    hours_left = (deadline - now).total_seconds() / 3600
    if hours_left < float(profile.min_hours_to_deadline):
        return {"verdict": "ESCALATE", "reasons": ["deadline_too_close"], "evidence": None}

    # 9. Evidence discipline: hard claims must be verified against the source.
    import verify as verify_mod
    if not verify_mod.hard_claims_verified(ex):
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}
    eligibility = ex.claim("eligibility")
    if eligibility is not None and eligibility.status != "verified":
        return {"verdict": "ESCALATE", "reasons": ["terms_ambiguous"], "evidence": None}

    # 10. Fit.
    if not fit_pass:
        return {"verdict": "SKIP", "reasons": ["fit_fail"], "evidence": None}

    # 11. Clean.
    return {"verdict": "DRAFT",
            "reasons": ["fee_zero", "deadline_ok", "no_account_needed", "fit_pass"],
            "evidence": None}
