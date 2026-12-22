; Java calls and imports, for the call graph. Capture names match python/refs.scm
; so graph_file stays language-agnostic; @package is handled there for the JVM side.

; ── package and imports ──────────────────────────────────────────────────────

(package_declaration [(identifier) (scoped_identifier)] @package)

(import_declaration
  (scoped_identifier
    scope: (_) @module
    name: (identifier) @name)
  .) @import

(import_declaration
  [(scoped_identifier) (identifier)] @module
  (asterisk) @name) @import

; ── calls ────────────────────────────────────────────────────────────────────
; A receiver may be any expression; graph_file reduces it to a chain such as
; `this.repo.load(1)` and skips the call when it cannot.

(method_invocation
  name: (identifier) @name
  !object) @call

(method_invocation
  object: (_) @receiver
  name: (identifier) @name) @call

(object_creation_expression
  type: [(type_identifier) @name (generic_type (type_identifier) @name)]) @call

; A method reference such as `repo::save` counts as a call; `Repo::new` does not.
(method_reference
  .
  (_) @receiver
  (identifier) @name .) @call

; ── typed declarations ───────────────────────────────────────────────────────
; So `repo.save()` resolves via the receiver's declared type. `Repo<T>` is `Repo`.
; A `var` takes its initializer, typed when the call graph is resolved.

(field_declaration
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  declarator: (variable_declarator name: (identifier) @var))

(local_variable_declaration
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  declarator: (variable_declarator name: (identifier) @var)
  (#not-eq? @type "var"))

(local_variable_declaration
  type: (type_identifier) @_var
  declarator: (variable_declarator
    name: (identifier) @var
    value: (_) @value)
  (#eq? @_var "var"))

(formal_parameter
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  name: (identifier) @var)

(enhanced_for_statement
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  name: (identifier) @var)
