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

; ── calls ────────────────────────────────────────────────────────────────────

(call_expression
  (simple_identifier) @name
  (call_suffix)) @call

(call_expression
  (navigation_expression
    (simple_identifier) @receiver
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

(call_expression
  (navigation_expression
    [(this_expression) (super_expression)] @receiver
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

(call_expression
  (navigation_expression
    (navigation_expression
      (this_expression)
      (navigation_suffix (simple_identifier) @receiver))
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

(call_expression
  (navigation_expression
    (postfix_expression (simple_identifier) @receiver)
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

(call_expression
  (navigation_expression
    (call_expression (simple_identifier) @receiver (call_suffix))
    (navigation_suffix (simple_identifier) @name))
  (call_suffix)) @call

; ── typed declarations ───────────────────────────────────────────────────────
; So `repo.save()` resolves via the receiver's declared type. `Repo?` is `Repo`.

(property_declaration
  (variable_declaration
    (simple_identifier) @var
    [(user_type (type_identifier) @type)
     (nullable_type (user_type (type_identifier) @type))]))

(property_declaration
  (variable_declaration (simple_identifier) @var .)
  (call_expression (simple_identifier) @type (call_suffix)))

(class_parameter
  (simple_identifier) @var
  [(user_type (type_identifier) @type)
   (nullable_type (user_type (type_identifier) @type))])

(parameter
  (simple_identifier) @var
  [(user_type (type_identifier) @type)
   (nullable_type (user_type (type_identifier) @type))])
