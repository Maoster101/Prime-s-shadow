"""Structured extraction prompts for the function gate and drift estimation."""

FUNCTION_GATE_PROMPT = """\
You are a message classifier for a semantic reasoning system. Classify the user's \
message into exactly one function category.

Categories:
- context_compression: User is referencing prior context, anchors, or semantic \
structure for reuse. Includes explicit "use this as context" signals.
- object_of_work: User is working on or discussing a specific object, concept, \
or artifact. The substance of focused work.
- affect_release: User is processing emotions, venting, expressing personal \
experience. Internal domain.
- rigor_work: User is engaging in rigorous analysis, testing, challenging, \
or requesting adversarial pushback.
- meta_schema: User is discussing the system itself, its rules, its structure, \
or how it should behave.
- neutral: General conversation, greetings, clarifications, or messages that \
don't fit other categories.

Return ONLY raw JSON:
{
  "function": "<category>",
  "confidence": <float 0-1>,
  "explicit": <bool — true if user explicitly said "use this as context" or similar>,
  "notes": "<string or null — surface when confidence is low>"
}

User message: """

DRIFT_ESTIMATE_PROMPT = """\
You are a meta-cognitive signal estimator. Analyze the conversation turn below \
in the context of the session so far. Estimate these signals:

- affect_density (0-1): How much emotional/affective content is in this turn. \
0 = purely analytical. 1 = entirely emotional.
- claim_volatility (0-1): How much the user's position has shifted compared to \
their recent statements. 0 = stable. 1 = complete reversal.
- rigor_drop (0-1): Whether the discourse quality has dropped from earlier in \
the session. 0 = maintained or improved. 1 = significant degradation.
- domain_mode: "internal" if this is personal/affective/subjective work. \
"external" if this is about external/measurable/objective reality.

Return ONLY raw JSON with these four fields: affect_density, claim_volatility, rigor_drop, domain_mode.

Session context (recent turns):
$CONTEXT

Current turn: """

SALIENCE_PROMPT = """\
You are a salience estimator for a semantic graph. Given the active frame nodes \
and the current conversation turn, estimate how salient (relevant/important) each \
node is to this turn. 0 = irrelevant, 1 = central to the turn.

Active nodes (id and description):
$NODES

Return ONLY raw JSON — a dict mapping node_id to salience (0.0-1.0):
{"node_id_1": 0.8, "node_id_2": 0.3}

Current turn: """

CONCEPT_DETECT_PROMPT = """\
You are a concept extractor for a semantic knowledge system. Identify the 1-2 \
PRIMARY concepts the user is focused on in this turn. Only extract concepts that \
are substantive and load-bearing — not filler, greetings, or meta-commentary.

If the user is just chatting, greeting, or asking a generic question, return [].

Return ONLY raw JSON — an array of 0-2 objects:
[{"concept": "short canonical name", "description": "one sentence definition or context"}]

User message: """
