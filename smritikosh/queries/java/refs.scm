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

(method_invocation
  name: (identifier) @name
  !object) @call

(method_invocation
  object: (identifier) @receiver
  name: (identifier) @name) @call

(method_invocation
  object: (this) @receiver
  name: (identifier) @name) @call

(method_invocation
  object: (super) @receiver
  name: (identifier) @name) @call

(method_invocation
  object: (field_access
    object: (this)
    field: (identifier) @receiver)
  name: (identifier) @name) @call

(method_invocation
  object: (object_creation_expression
    type: [(type_identifier) @receiver (generic_type (type_identifier) @receiver)])
  name: (identifier) @name) @call

(object_creation_expression
  type: [(type_identifier) @name (generic_type (type_identifier) @name)]) @call

; ── typed declarations ───────────────────────────────────────────────────────
; So `repo.save()` resolves via the receiver's declared type. `Repo<T>` is `Repo`.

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
    value: (object_creation_expression
      type: [(type_identifier) @type (generic_type (type_identifier) @type)]))
  (#eq? @_var "var"))

(formal_parameter
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  name: (identifier) @var)

(enhanced_for_statement
  type: [(type_identifier) @type (generic_type (type_identifier) @type)]
  name: (identifier) @var)
