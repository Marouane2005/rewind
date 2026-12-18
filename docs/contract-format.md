# Contract format

Contracts are UTF-8 YAML, at most 256 KiB, nesting depth at most 16, and at most 2000 nodes. Anchors, aliases, merge keys, and duplicate keys are rejected. Models use Pydantic v2 with `extra=forbid` and strict types: the string `"false"` is not a boolean, and a string is not a list of characters.

`input_schema` is JSON Schema draft 2020-12.

## Shape

```yaml
contract_version: 1
tenant: local
server_name: example
tools:
  - name: create_order
    operation: create          # create or follow_up
    effect: mutating           # read or mutating
    verification: verifiable   # verifiable or unverifiable
    mutating_unverifiable: false
    business_key:
      trust: CONTRACT_DERIVED_KEY
      fields: [order_id]
    input_schema:
      type: object
      additionalProperties: false
      properties:
        order_id: {type: string}
    rules:
      - {">": [{"var": "input.amount"}, 0]}
    redact:
      input: ["$.input.card_token"]
      output: []
```

`tenant` defaults to `local`. Phase 1 has one local tenant string so keys can be scoped. It is not a tenancy implementation.

`verification: unverifiable` is valid only for `effect: mutating`, and then `mutating_unverifiable` must be true. Any other opt-in is rejected.

## Business-key trust

| Trust | Meaning in Phase 1 |
| --- | --- |
| `UPSTREAM_ISSUED_ID` | One input field carrying an id the upstream already issued. Allowed only on `follow_up`. Not available for `create`. |
| `CONTRACT_DERIVED_KEY` | One or more input fields declared by the contract. |
| `CLIENT_SUPPLIED_KEY` | `_rewind.business_op_key`. No contract fields. Scoped as `tenant/server/tool/key`. |
| `CALL_ID_FALLBACK` | The JSON-RPC id only. A new id is a different key even when the arguments match. |

A client-supplied key is rejected when the trust is not `CLIENT_SUPPLIED_KEY`. Phase 1 stores the scope on the journal row. It does not drop the second call or replay the first result, and it does not retry `IN_DOUBT`.

## `_rewind` metadata

Allowed only as `params._rewind`:

```json
{"business_op_key": "optional", "parent_call_id": "optional"}
```

Unknown keys are rejected. The object is removed before the upstream write. The same key inside `arguments` is rejected rather than stripped, because stripping it would change the tool payload.

## Compensation

A tool may carry an optional `compensation` block (Phase 5). It says which other tool undoes it, how to build that tool's arguments from the original call, and how to read the compensating reply. A contract without the block loads exactly as before and keeps `contract_version: 1`. The proxy never acts on the block: only the operator commands `rewind compensation plan` and `rewind compensation run` read it (see [operations.md](operations.md#running-a-compensation)).

```yaml
contract_version: 1
server_name: orders
tools:
  - name: create_order
    operation: create
    effect: mutating
    verification: verifiable
    mutating_unverifiable: false
    business_key: {trust: CALL_ID_FALLBACK, fields: []}
    input_schema:
      type: object
      required: [sku, amount_minor]
      properties:
        sku: {type: string}
        amount_minor: {type: integer}
    compensation:
      tool: cancel_order                 # another mutating tool of this contract
      arguments:                         # each value is exactly one of path | const | logic
        order_id: {path: "$.output.structuredContent.order_id"}
        reason: {const: "operator compensation"}
        tag: {logic: {"cat": [{"var": "input.sku"}, "-undo"]}}
      success_rule: {"==": [{"var": "output.structuredContent.status"}, "refunded"]}
      monetary:                          # optional; absent means non-monetary
        currency_code: EUR               # three upper-case letters
        minor_unit_exponent: 2           # 0 to 18
        target_amount_path: "$.input.amount_minor"
        reversed_amount_path: "$.output.structuredContent.refunded_minor"
  - name: cancel_order
    operation: follow_up
    effect: mutating
    verification: verifiable
    mutating_unverifiable: false
    business_key: {trust: CALL_ID_FALLBACK, fields: []}
    input_schema:
      type: object
      required: [order_id, reason]
      properties:
        order_id: {type: string}
        reason: {type: string}
        tag: {type: string}
```

`input` is the original call's arguments and `output` is the `result` object of its reply, both taken from the operator's source file and checked against the hashes in the journal (REWIND stores neither). Fields:

| Field | Rule |
| --- | --- |
| `tool` | Declared in the same contract, not the tool itself, and without a `compensation` block of its own (no chains). Both tools must be `effect: mutating` |
| `arguments` | A map from argument name to exactly one of `path` (the path grammar below, rooted at `$.input` or `$.output`), `const` (any YAML value, used as is) or `logic` (bounded JSON logic, `var` roots `input` and `output`). May be empty only if the compensating tool's `input_schema` accepts `{}`. The derived arguments must pass the compensating tool's own `input_schema` and `rules`, or `plan` refuses |
| `success_rule` | Bounded JSON logic over `input` and `output`, where `output` is now the compensating reply's `result`. True means the upstream reported success |
| `partial_rule` | Optional, non-monetary only. True means the upstream reported a partial compensation; it is stored as `FAILED` with the outcome `PARTIAL_NON_MONETARY`, and it allows `COMP_CONFIRMED_PARTIAL` for a non-monetary compensation |
| `monetary` | Optional. `target_amount_path` starts at `$.input` or `$.output`, `reversed_amount_path` at `$.output` (the compensating reply). Amounts are integer minor units; a float, string, boolean or negative value is never accepted as an amount. A monetary block cannot declare `partial_rule` |

How a compensating reply is classified:

| Reply | Non-monetary | Monetary |
| --- | --- | --- |
| JSON-RPC `error`, or `result.isError` true | `FAILED` (reported by the upstream) | `FAILED`, reversed 0 |
| `success_rule` true | `COMPLETE` | reversed = target `COMPLETE`; 0 < reversed < target `PARTIAL`; reversed 0 `FAILED` |
| `partial_rule` true (when declared) | `PARTIAL_NON_MONETARY` (stored `FAILED`) | not applicable |
| `success_rule` false, a missing, non-integer, negative or over-target amount, or anything else | `IN_DOUBT` | `IN_DOUBT` |

REWIND never guesses an outcome it cannot classify. Every error is reported at load time as one `CompensationContractError` naming the tool, and nothing is partly loaded.

## JSON logic

Rules are a bounded subset. There is no `eval`. Limits are depth 8, 64 nodes, and 16384 canonical JSON bytes. A rule must evaluate to boolean true. Missing `var` paths yield `None` unless a default is given. `==` does not treat `true` as `1`. Numeric operators reject booleans. Division by zero is an error.

Allowed operators: `var`, `missing`, `missing_some`, `if`, `==`, `===`, `!=`, `!==`, `!`, `!!`, `and`, `or`, comparisons, `+`, `-`, `*`, `/`, `%`, `min`, `max`, `cat`, `substr`, `in`, `all`, `none`, `some`.

`===` and `!==` use the same comparison as `==` and `!=` in this subset because the evaluator does not coerce types.

An array inside an operator's arguments is a literal whose elements are evaluated, so `{"in": [{"var": "input.currency"}, ["EUR", "USD"]]}` and `{"missing_some": [1, ["input.a", "input.b"]]}` work. A rule itself must be an object. `all` over an empty list is false, as in JsonLogic, so a rule cannot pass vacuously; `none` over an empty list is true and `some` is false. `missing` reports only absent keys; a key that is present with a `null` value is not missing.

## Redaction paths

```text
path    := "$." ("input" | "output") segment*
segment := "." IDENT | "[" NUMBER "]" | "[" STRING "]"
```

No wildcards, recursive descent, filters, or unions. The same grammar is used by compensation `path` arguments and the `monetary` amount paths. `redact.input` paths must start at `$.input`, and `redact.output` paths at `$.output`. Redaction replaces a present value with `"<redacted>"`. The proxy does not log tool arguments; the hash stored in the journal is not a substitute for keeping the preimage out of stderr.
