; Kotlin calls and imports, for the call graph. Capture names match python/refs.scm
; so graph_file stays language-agnostic; @package is handled there for the JVM side.

; ── package and imports ──────────────────────────────────────────────────────
; An import is one flat dotted path, so only @module is captured and graph_file
; splits the last segment off as the imported name.

(package_header (identifier) @package)

(import_header
  (identifier) @module
  (wildcard_import) @name) @import

(import_header
  (identifier) @module
  (import_alias (type_identifier) @alias)) @import

(import_header
  (identifier) @module
  .) @import

; A comment after an import, such as a following KDoc, parses inside it.
(import_header
  (identifier) @module
  .
  [(line_comment) (multiline_comment)]) @import

; ── calls ────────────────────────────────────────────────────────────────────
; A receiver may be any expression; graph_file reduces it to a chain such as
; `this.repo.load(1)` and skips the call when it cannot.

(call_expression
  (simple_identifier) @name
  (call_suffix)) @call

(call_expression
  (navigation_expression
    .
    (_) @receiver
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

; A function reference counts as a call. `repo::save` and `::top` parse as
; callable_reference, `this::handle` and `a.b::c` as a navigation with `::`.

(callable_reference
  (type_identifier)? @receiver
  (simple_identifier) @name) @call

(navigation_expression
  .
  (_) @receiver
  (navigation_suffix "::" (simple_identifier) @name)) @call

; ── typed declarations ───────────────────────────────────────────────────────
; So `repo.save()` resolves via the receiver's declared type. `Repo?` is `Repo`;
; graph_file keeps the last type argument, so `cards.first()` is a `Card`.
; An untyped `val` takes its initializer, typed when the call graph is resolved.

(property_declaration
  (variable_declaration
    (simple_identifier) @var
    [(user_type) @type (nullable_type (user_type) @type)]))

(property_declaration
  (variable_declaration (simple_identifier) @var .)
  (_) @value)

(class_parameter
  (simple_identifier) @var
  [(user_type) @type (nullable_type (user_type) @type)])

(parameter
  (simple_identifier) @var
  [(user_type) @type (nullable_type (user_type) @type)])
