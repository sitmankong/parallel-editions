# -*- coding: utf-8 -*-
"""LLM refinement of low-confidence alignment windows.

Design for small local models (10GB VRAM class) — every LLM answer passes a
three-layer defence before it can touch the data:
  1. STRUCTURAL VERIFY  — output must be a partition of the window's sentence
     indices (each used exactly once, monotonic on both sides). Indices, not
     char offsets: small models miscount CJK offsets, they don't miscount "Z3".
  2. RETRY WITH ERROR   — a failed answer is re-prompted with the specific
     validation error appended (up to `max_attempts`).
  3. EMBEDDING ARBITER  — a structurally-valid regrouping is only ACCEPTED if
     LaBSE similarity actually improves vs Bertalign's original grouping.
     Otherwise the original beads are kept (flagged loose). The LLM can never
     make the data worse than the deterministic baseline.
"""
import json, re, urllib.request

# ------------------------------------------------------------------ clients

class OpenAICompatClient:
    """Works with Ollama (http://localhost:11434/v1), LM Studio, llama.cpp
    server, vLLM — anything speaking the /chat/completions dialect."""
    def __init__(self, base_url, model, api_key=None, temperature=0.0):
        self.base_url = base_url.rstrip("/")
        self.model, self.api_key, self.temperature = model, api_key, temperature

    def complete(self, system, user):
        payload = {"model": self.model, "temperature": self.temperature,
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user}]}
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     **({"Authorization": "Bearer " + self.api_key} if self.api_key else {})})
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]


class OllamaClient:
    """Ollama's native chat API with thinking disabled and JSON constrained.

    Alignment needs a short machine-readable partition, not a long reasoning
    trace.  The native API exposes these controls more reliably than the
    OpenAI-compatible facade.
    """
    def __init__(self, base_url, model, temperature=0.0, num_predict=512,
                 num_ctx=2048, timeout=600, think=False):
        base_url = base_url.rstrip("/")
        if base_url.endswith("/v1"):
            base_url = base_url[:-3]
        self.base_url = base_url
        self.model = model
        self.temperature = temperature
        self.num_predict = num_predict
        self.num_ctx = num_ctx
        self.timeout = timeout
        self.think = think

    def complete_json_array(self, system, user, item_schema, field="items"):
        """Request a schema-constrained JSON array and return it unwrapped."""
        response_schema = {
            "type": "object",
            "properties": {
                field: {
                    "type": "array",
                    "items": item_schema,
                },
            },
            "required": [field],
            "additionalProperties": False,
        }
        payload = {
            "model": self.model,
            "stream": False,
            "think": self.think,
            "format": response_schema,
            "options": {"temperature": self.temperature,
                        "num_predict": self.num_predict,
                        "num_ctx": self.num_ctx},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user +
                          "\nFor the response schema, put the requested array in the `%s` field." % field}],
        }
        req = urllib.request.Request(
            self.base_url + "/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        content = data["message"]["content"]
        try:
            wrapped = json.loads(content)
            if isinstance(wrapped, dict) and isinstance(wrapped.get(field), list):
                return json.dumps(wrapped[field], ensure_ascii=False)
        except (TypeError, ValueError):
            pass
        return content

    def complete(self, system, user):
        group_item_schema = {
            "type": "object",
            "properties": {
                "en": {"type": "array", "items": {"type": "integer"}},
                "zh": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["en", "zh"],
            "additionalProperties": False,
        }
        return self.complete_json_array(system, user, group_item_schema, "groups")

class AnthropicClient:
    def __init__(self, model, api_key):
        self.model, self.api_key = model, api_key

    def complete(self, system, user):
        payload = {"model": self.model, "max_tokens": 2048, "system": system,
                   "messages": [{"role": "user", "content": user}]}
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-api-key": self.api_key,
                     "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.loads(r.read().decode("utf-8"))
        return "".join(b.get("text", "") for b in data["content"])

class MockClient:
    """Scripted responses, for tests."""
    def __init__(self, responses):
        self.responses, self.calls = list(responses), 0

    def complete(self, system, user):
        self.calls += 1
        return self.responses.pop(0)

# ------------------------------------------------------------------ parsing

def strip_think(text):
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S)

def extract_json(text):
    """Last fenced JSON block, else first balanced [...] array."""
    text = strip_think(text)
    fences = re.findall(r"```(?:json)?\s*(.*?)```", text, re.S)
    for cand in reversed(fences):
        try:
            return json.loads(cand)
        except Exception:
            pass
    start = text.find("[")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "[": depth += 1
            elif text[i] == "]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except Exception:
                        break
        start = text.find("[", start + 1)
    raise ValueError("no JSON array found in response")

# ------------------------------------------------------------------ verify

def validate(groups, n_en, n_zh):
    """Structural checks. Raises ValueError with a specific, promptable message."""
    if not isinstance(groups, list) or not groups:
        raise ValueError("output must be a non-empty JSON array of groups")
    seen_en, seen_zh = [], []
    for g in groups:
        if not isinstance(g, dict) or "en" not in g or "zh" not in g:
            raise ValueError('each group must be {"en": [...], "zh": [...]}')
        for key, seen, n in (("en", seen_en, n_en), ("zh", seen_zh, n_zh)):
            idxs = g[key]
            if not isinstance(idxs, list) or not all(isinstance(x, int) for x in idxs):
                raise ValueError('"%s" must be a list of integers' % key)
            for x in idxs:
                if not (1 <= x <= n):
                    raise ValueError("%s index %d out of range 1..%d" % (key, x, n))
            if idxs != sorted(idxs):
                raise ValueError("%s indices inside a group must be ascending" % key)
            if idxs and len(idxs) != idxs[-1] - idxs[0] + 1:
                raise ValueError("%s indices inside a group must be contiguous" % key)
            seen.extend(idxs)
        if not g["en"] and not g["zh"]:
            raise ValueError("a group cannot be empty on both sides")
    for key, seen, n in (("en", seen_en, n_en), ("zh", seen_zh, n_zh)):
        missing = sorted(set(range(1, n + 1)) - set(seen))
        dupes = sorted({x for x in seen if seen.count(x) > 1})
        if missing:
            raise ValueError("missing %s indices: %s (every sentence must appear exactly once)" % (key, missing))
        if dupes:
            raise ValueError("duplicated %s indices: %s" % (key, dupes))
        if seen != sorted(seen):
            raise ValueError("%s groups must be in source order (monotonic)" % key)
    return True

# ------------------------------------------------------------------ prompt

SYSTEM = ("You align two translations of the same passage (English / Chinese). "
          "Group the numbered sentences into meaning-equivalent beads. "
          "Reply with ONLY a JSON array, no commentary.")

def build_prompt(en_sents, zh_sents):
    lines = ["English sentences:"]
    lines += ["E%d: %s" % (i + 1, s) for i, s in enumerate(en_sents)]
    lines.append("\nChinese sentences:")
    lines += ["Z%d: %s" % (i + 1, s) for i, s in enumerate(zh_sents)]
    lines.append("""
Partition ALL sentences into aligned groups. Rules:
- every E and Z index appears in EXACTLY one group; keep source order; indices in a group must be contiguous
- a group links the English and Chinese that express the SAME content (1:1, 1:many, many:1, many:many all allowed)
- if a sentence truly has no counterpart, give it its own group with the other side empty
Answer with JSON only, e.g. [{"en":[1],"zh":[1,2]},{"en":[2,3],"zh":[3]}]""")
    return "\n".join(lines)

# ------------------------------------------------------------------ windows

def build_windows(beads, scores, loose_below, pad=1, max_side=8):
    """Contiguous runs of low-score beads, padded with `pad` confident neighbours."""
    low = [i for i, s in enumerate(scores) if s < loose_below]
    if not low:
        return []
    runs, start = [], low[0]
    for a, b in zip(low, low[1:]):
        if b != a + 1:
            runs.append((start, a)); start = b
    runs.append((start, low[-1]))
    windows = []
    for a, b in runs:
        a, b = max(0, a - pad), min(len(beads) - 1, b + pad)
        n_en = sum(len(beads[i][0]) for i in range(a, b + 1))
        n_zh = sum(len(beads[i][1]) for i in range(a, b + 1))
        if n_en == 0 or n_zh == 0 or n_en > max_side or n_zh > max_side:
            continue                      # too big / one-sided → leave to manual review
        windows.append((a, b))
    return windows

# ------------------------------------------------------------------ driver

def refine_window(client, embed_fn, en_sents, zh_sents, orig_beads, max_attempts=3, min_gain=0.005):
    """Returns (accepted: bool, groups_or_None, log). Indices in groups are window-local (1-based)."""
    n_en, n_zh = len(en_sents), len(zh_sents)
    prompt, log = build_prompt(en_sents, zh_sents), []
    for attempt in range(1, max_attempts + 1):
        try:
            groups = extract_json(client.complete(SYSTEM, prompt))
            validate(groups, n_en, n_zh)
        except (ValueError, KeyError) as e:
            log.append("attempt %d rejected: %s" % (attempt, e))
            prompt = build_prompt(en_sents, zh_sents) + \
                "\n\nYour previous answer failed validation: %s\nOutput corrected JSON only." % e
            continue
        # embedding arbiter: does the regrouping actually score better?
        def mean_cos(pairs):
            pairs = [p for p in pairs if p[0] and p[1]]
            if not pairs:
                return 0.0
            texts = [" ".join(en_sents[i - 1] for i in p[0]) for p in pairs] + \
                    [" ".join(zh_sents[i - 1] for i in p[1]) for p in pairs]
            vecs = embed_fn(texts)
            n = len(pairs)
            return sum(float((vecs[k] * vecs[n + k]).sum()) for k in range(n)) / n
        new = mean_cos([(g["en"], g["zh"]) for g in groups])
        old = mean_cos(orig_beads)
        if new > old + min_gain:
            log.append("attempt %d ACCEPTED: %.3f -> %.3f" % (attempt, old, new))
            return True, groups, log
        log.append("attempt %d valid but not better (%.3f vs %.3f) — keeping baseline" % (attempt, new, old))
        return False, None, log
    log.append("all attempts failed validation — keeping baseline")
    return False, None, log
