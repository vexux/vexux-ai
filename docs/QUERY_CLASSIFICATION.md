# Deterministic fraud-query classification

`apps.fraud.query_classifier.classify_query` provides a pure, rule-based
classification step. It does not call a model, access a data source, or grant
permissions. Its result includes the detected category and intent, normalized
role, resolved customer ID when reliable, proposed action, missing information,
and an internal reason code.

## Categories

- `CUSTOMER_INVESTIGATION`: a customer-targeted investigation request.
- `CUSTOMER_EVIDENCE`: a request for customer records or related evidence.
- `FRAUD_ANALYSIS`: analysis of fraud indicators, behavior, or patterns.
- `FRAUD_POLICY`: policy, alert-handling, monitoring, and procedure questions.
- `CLARIFICATION_REQUIRED`: a fraud-domain request without enough reliable
  information to route safely.
- `UNSUPPORTED_QUERY`: content outside the fraud and policy scope or disallowed
  for the supplied role.

## Precedence

1. Explicit customer-record retrieval is detected before general policy
   phrasing, so a request to show a customer's transactions remains an evidence
   request even if it also mentions policy.
2. Explicit fraud-policy intent precedes generic investigation wording.
3. Investigation intent is classified next; a customer identifier is required
   unless a recognized follow-up supplies a reliable identifier.
4. Fraud analysis is distinguished from policy guidance and customer evidence.
   Current customer-scoped analysis requires a customer ID; an unscoped request
   returns a clarification action.
5. Ambiguous domain requests require clarification. Clearly unrelated content
   is unsupported.
6. Role restrictions are applied to the detected intent. Support is restricted
   to policy guidance; customer investigation/evidence and fraud analysis are
   classified as unsupported for Support. Existing authorization checks remain
   authoritative and must still run before protected work.

## Conversation context

The classifier accepts only an explicit `ConversationContext` containing a
valid customer ID and `reliable=True`. Callers should set it only when their
existing conversation-follow-up logic has confidently established that the
current utterance refers to the same customer. The classifier does not infer a
customer from arbitrary previous text.

The `/api/v1/fraud/investigate` API uses the classification as a deterministic
routing preflight for unsupported and clarification-required queries. Supported
work continues through the existing fraud planner, policy retrieval, and
authorization paths. The endpoint's existing investigator-scope dependency
and resource checks remain authoritative; a Support classification does not
grant access or change which API routes the Support role can call. The
classifier is not a replacement for those paths.
