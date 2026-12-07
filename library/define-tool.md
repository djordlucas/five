# How to create a new tool (define_tool)
tags: tools,self-modification,define_tool

Use `define_tool` to add a capability. The tool is Python: its `tool.py`
reads a JSON object on stdin and writes its result to stdout; exit 0 = ok,
non-zero = error (the error text becomes your observation).

Flow: `define_tool` stages the source, trials it on a copy of the workspace,
and returns an approval id. A human must approve it (Approvals in the UI or
POST /api/v1/approvals/{id}) before it becomes callable. Refused trials never
activate. Runtime containers get no network; declare extra packages in
`requirements` (installed at build time, which may use the network).

Keep tools small and single-purpose. After approval, call the tool by name
with JSON arguments. If a trial fails, read the error, fix the source, and
define again.
