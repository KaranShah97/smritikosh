; Java calls and imports, for the call graph. Capture names match python/refs.scm
; so graph_file stays language-agnostic; @package is handled there for the JVM side.

(package_declaration (_) @package) @import

(import_declaration
  "import"
  .
  (scoped_identifier
    scope: (_) @module
    name: (identifier) @name)
  .) @import

(import_declaration
  [(scoped_identifier) (identifier)] @module
  (asterisk) @name) @import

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
  object: (object_creation_expression
    type: (type_identifier) @receiver)
  name: (identifier) @name) @call

(object_creation_expression
  type: (type_identifier) @name) @call
