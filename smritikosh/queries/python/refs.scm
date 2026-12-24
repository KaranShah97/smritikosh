(call function: (identifier) @name) @call

(call
  function: (attribute
    object: (identifier) @receiver
    attribute: (identifier) @name)) @call

(call
  function: (attribute
    object: [(call) (parenthesized_expression)] @result
    attribute: (identifier) @name)) @call

(assignment left: (identifier) @local) @binding
(assignment left: [(pattern_list) (tuple_pattern) (list_pattern)] @targets) @unpack
(parameters (identifier) @local @binding)
(default_parameter name: (identifier) @local) @binding
(typed_parameter (identifier) @local) @binding
(typed_default_parameter name: (identifier) @local) @binding
(for_statement left: (identifier) @item right: (_) @iterable body: (block) @loop)

; Lambda parameters and comprehension variables exist only inside @inner.
(lambda
  parameters: (lambda_parameters [
    (identifier) @local
    (default_parameter name: (identifier) @local)
    (list_splat_pattern (identifier) @local)
    (dictionary_splat_pattern (identifier) @local)
  ])) @inner
(list_comprehension
  (for_in_clause left: [
    (identifier) @local
    (pattern_list (identifier) @local)
    (tuple_pattern (identifier) @local)
  ])) @inner
(set_comprehension
  (for_in_clause left: [
    (identifier) @local
    (pattern_list (identifier) @local)
    (tuple_pattern (identifier) @local)
  ])) @inner
(dictionary_comprehension
  (for_in_clause left: [
    (identifier) @local
    (pattern_list (identifier) @local)
    (tuple_pattern (identifier) @local)
  ])) @inner
(generator_expression
  (for_in_clause left: [
    (identifier) @local
    (pattern_list (identifier) @local)
    (tuple_pattern (identifier) @local)
  ])) @inner

; `with ... as`, `except ... as`, walrus and tuple loop targets bind
; function locals whose type is not known.
(as_pattern
  alias: (as_pattern_target [
    (identifier) @local
    (tuple (identifier) @local)
  ])) @untyped
(named_expression name: (identifier) @local) @untyped
(for_statement
  left: [
    (pattern_list (identifier) @local)
    (tuple_pattern (identifier) @local)
  ]) @untyped

((assignment
   left: (attribute
     object: (identifier) @_self
     attribute: (identifier) @field)) @binding
 (#eq? @_self "self"))

(call
  function: (attribute
    object: (attribute object: (identifier)) @result
    attribute: (identifier) @name)) @call

(import_statement name: (dotted_name) @module) @import

(import_statement
  name: (aliased_import
    name: (dotted_name) @module
    alias: (identifier) @alias)) @import

(import_from_statement
  module_name: (_) @module
  name: (dotted_name) @name) @import

(import_from_statement
  module_name: (_) @module
  name: (aliased_import
    name: (dotted_name) @name
    alias: (identifier) @alias)) @import
