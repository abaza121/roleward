"""The engine runtime: the operation facade, its closed registry and the D-06 error model.

`facade` is the one internal entry point every caller uses — it validates the payload and options,
runs the registered handler, translates a model-gateway refusal and wraps the result in
`OperationResult`. `operation_registry` owns the closed name-to-operation table and the internal
`describe_contracts` operation. `errors` owns `RolewardError`, its six families and the allowlisted
detail keys, and knows no HTTP status: the API's single `CODE_TO_STATUS` table is the only place a
code becomes a status.

Like `roleward.engine.contracts`, this package exports no names directly: import the module that
owns the behaviour, so a reader can tell an operation definition from the facade that runs it. The
policy is also what keeps the import graph acyclic — `roleward.engine.ports.model_gateway` imports
`roleward.engine.runtime.errors`, so an eager re-export of the facade here would close a cycle back
into the port while that port module was still initialising.
"""
