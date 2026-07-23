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
                 num_ctx=2048, timeout=600, think=False,
                 presence_penalty=0.0, repeat_penalty=1.0):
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
        self.presence_penalty = presence_penalty
        self.repeat_penalty = repeat_penalty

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
                        "presence_penalty": self.presence_penalty,
                        "repeat_penalty": self.repeat_penalty,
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
        return self.complete_alignment(system, user)

    def complete_alignment(self, system, user, n_en=None, n_zh=None):
        """Complete an alignment request, constraining indices when known."""
        def index_schema(maximum):
            schema = {"type": "integer", "minimum": 1}
            if maximum is not None:
                schema["maximum"] = maximum
            return schema

        group_item_schema = {
            "type": "object",
            "properties": {
                "en": {"type": "array", "items": index_schema(n_en),
                       "uniqueItems": True},
                "zh": {"type": "array", "items": index_schema(n_zh),
                       "uniqueItems": True},
            },
            "required": ["en", "zh"],
            "additionalProperties": False,
        }
        return self.complete_json_array(system, user, group_item_schema, "groups")

class AnthropicClient:
    def __init__(self, model, api_key, temperature=0.0):
        self.model, self.api_key, self.temperature = model, api_key, temperature

    def complete(self, system, user):
        payload = {"model": self.model, "max_tokens": 2048, "system": system,
                   "temperature": self.temperature,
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
        self.responses, self.calls, self.prompts = list(responses), 0, []

    def complete(self, system, user):
        self.calls += 1
        self.prompts.append(user)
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

def build_prompt(en_sents, zh_sents, baseline=None):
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
    lines.append(
        "Before answering, verify that the en arrays together contain exactly %s "
        "and the zh arrays together contain exactly %s. Do not invent any other index."
        % (list(range(1, len(en_sents) + 1)), list(range(1, len(zh_sents) + 1))))
    if baseline is not None:
        lines.append(
            "The deterministic baseline is %s. You may regroup it, but do not turn "
            "an index that is paired on both sides in the baseline into an unpaired gap."
            % json.dumps([{"en": e, "zh": z} for e, z in baseline]))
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
    padded = []
    for a, b in runs:
        a, b = max(0, a - pad), min(len(beads) - 1, b + pad)
        if padded and a <= padded[-1][1]:
            padded[-1] = (padded[-1][0], max(padded[-1][1], b))
        else:
            padded.append((a, b))

    windows = []
    for a, b in padded:
        n_en = sum(len(beads[i][0]) for i in range(a, b + 1))
        n_zh = sum(len(beads[i][1]) for i in range(a, b + 1))
        if n_en == 0 or n_zh == 0 or n_en > max_side or n_zh > max_side:
            continue                      # too big / one-sided → leave to manual review
        windows.append((a, b))
    return windows

# ------------------------------------------------------------------ driver

def refine_window(client, embed_fn, en_sents, zh_sents, orig_beads,
                  max_attempts=3, min_gain=0.005, audit=None):
    """Returns (accepted: bool, groups_or_None, log). Indices in groups are window-local (1-based)."""
    n_en, n_zh = len(en_sents), len(zh_sents)
    base_prompt, log = build_prompt(en_sents, zh_sents, orig_beads), []
    prompt = base_prompt

    def mean_cos(pairs):
        pairs = [p for p in pairs if p[0] and p[1]]
        if not pairs:
            return 0.0
        texts = [" ".join(en_sents[i - 1] for i in p[0]) for p in pairs] + \
                [" ".join(zh_sents[i - 1] for i in p[1]) for p in pairs]
        vecs = embed_fn(texts)
        n = len(pairs)
        return sum(float((vecs[k] * vecs[n + k]).sum()) for k in range(n)) / n

    baseline_groups = [{"en": list(en), "zh": list(zh)} for en, zh in orig_beads]
    old = mean_cos(orig_beads)
    if audit is not None:
        audit["attempts"] = []
        audit["baseline_score"] = old
    for attempt in range(1, max_attempts + 1):
        response = ""
        # Store the original score on every call, including calls whose output
        # later fails JSON or structural validation.
        record = {"attempt": attempt, "baseline_score": old}
        try:
            if hasattr(client, "complete_alignment"):
                response = client.complete_alignment(SYSTEM, prompt, n_en, n_zh)
            else:
                response = client.complete(SYSTEM, prompt)
            record["response"] = response
            groups = extract_json(response)
            validate(groups, n_en, n_zh)
            baseline_paired_en = {i for en, zh in orig_beads if en and zh for i in en}
            baseline_paired_zh = {i for en, zh in orig_beads if en and zh for i in zh}
            proposed_paired_en = {i for group in groups if group["en"] and group["zh"]
                                  for i in group["en"]}
            proposed_paired_zh = {i for group in groups if group["en"] and group["zh"]
                                  for i in group["zh"]}
            lost_en = sorted(baseline_paired_en - proposed_paired_en)
            lost_zh = sorted(baseline_paired_zh - proposed_paired_zh)
            if lost_en or lost_zh:
                raise ValueError(
                    "proposal turns baseline-paired indices into gaps: en=%s zh=%s"
                    % (lost_en, lost_zh))
        except (ValueError, KeyError) as e:
            log.append("attempt %d rejected: %s" % (attempt, e))
            record["error"] = str(e)
            if audit is not None:
                audit["attempts"].append(record)
            prompt = base_prompt + (
                "\n\nAttempt %d was invalid. Its exact output was:\n%s"
                "\nValidation error: %s"
                "\nRepair that output, check every required index, and output corrected JSON only."
                % (attempt, response[:2000], e))
            continue

        record["groups"] = groups
        if groups == baseline_groups:
            # The model copied the proposed baseline exactly. There is no need
            # to re-embed identical text, and recording this separately makes
            # threshold analysis distinguish "unchanged" from "different but
            # not better".
            record.update({"proposal_score": old, "unchanged": True,
                           "accepted": False})
            log.append("attempt %d UNCHANGED baseline (score %.6f)" % (attempt, old))
            if audit is not None:
                audit["attempts"].append(record)
            return False, None, log

        # Embedding arbiter: does a genuinely different regrouping score better?
        new = mean_cos([(g["en"], g["zh"]) for g in groups])
        record.update({"proposal_score": new, "unchanged": False})
        if new > old + min_gain:
            log.append("attempt %d ACCEPTED: %.3f -> %.3f" % (attempt, old, new))
            record["accepted"] = True
            if audit is not None:
                audit["attempts"].append(record)
            return True, groups, log
        log.append("attempt %d valid but not better (%.3f vs %.3f) — keeping baseline" % (attempt, new, old))
        record["accepted"] = False
        if audit is not None:
            audit["attempts"].append(record)
        return False, None, log
    log.append("all attempts failed validation — keeping baseline")
    return False, None, log
