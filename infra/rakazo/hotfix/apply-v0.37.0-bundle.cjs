// Apply the two Rakazo v0.37.0 bundle fixes (upstream PR #9629) to one bundled
// dist/index.js. Run inside the api/worker container as root with P set to the
// bundle path. Idempotent; aborts without writing if an expected anchor is missing.
const fs = require("fs");

const p = process.env.P;
if (!p) throw new Error("P is not set");

const original = fs.readFileSync(p, "utf8");
let s = original;

// Fix 1: expose an object parameter with oneOf/anyOf as an object schema.
{
  const marker = "function jsonField(spec) {";
  const anchor = "  const variants = Array.isArray(definition.oneOf)";
  const i = s.indexOf(marker);
  if (i < 0) throw new Error("jsonField anchor not found in " + p);
  const j = s.indexOf(anchor, i);
  if (j < 0) throw new Error("jsonField insertion anchor not found in " + p);
  const guard =
    '  if (definition.type === "object" && (Array.isArray(definition.oneOf) || Array.isArray(definition.anyOf))) {\n' +
    "    return jsonSchemaParameters(definition, options);\n" +
    "  }\n";
  if (!s.slice(i, j).includes(guard)) {
    s = s.slice(0, j) + guard + s.slice(j);
  }
}

// Fix 2: expand required-only oneOf/anyOf branches before Zod fromJSONSchema.
if (!s.includes("function expandRequiredOnlyUnions(")) {
  const marker = "function parseConnectorToolArgs(inputSchema2, args) {";
  const at = s.indexOf(marker);
  if (at < 0) throw new Error("parseConnectorToolArgs anchor not found in " + p);
  const call = "hoistPointerRefs(inputSchema2)";
  const ci = s.indexOf(call, at);
  if (ci < 0) throw new Error("parseConnectorToolArgs call anchor not found in " + p);
  s = s.slice(0, ci) + "hoistPointerRefs(expandRequiredOnlyUnions(inputSchema2))" + s.slice(ci + call.length);

  const at2 = s.indexOf(marker);
  const helper = `function expandRequiredOnlyUnions(node) {
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const literal = new Set(["const", "enum", "default", "examples"]);
  const maps = new Set(["properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"]);
  const walk = (n) => {
    if (Array.isArray(n)) return n.map(walk);
    if (!isObj(n)) return n;
    const out = {};
    for (const [k, v] of Object.entries(n)) {
      if (literal.has(k)) out[k] = v;
      else if (maps.has(k) && isObj(v)) out[k] = Object.fromEntries(Object.entries(v).map(([name, sub]) => [name, walk(sub)]));
      else out[k] = walk(v);
    }
    for (const key of ["oneOf", "anyOf"]) {
      const branches = out[key];
      if (Array.isArray(branches) && branches.length > 0 && out.type === "object" && isObj(out.properties) &&
          branches.every((b) => isObj(b) && Array.isArray(b.required) && Object.keys(b).every((k) => k === "required" || k === "title" || k === "description" || k === "$comment"))) {
        const base = { ...out };
        delete base[key];
        out[key] = branches.map((b) => ({ ...base, ...b, required: [...new Set([...(Array.isArray(base.required) ? base.required : []), ...b.required])] }));
      }
    }
    return out;
  };
  return walk(node);
}
`;
  s = s.slice(0, at2) + helper + s.slice(at2);
}

if (s === original) {
  console.log("already patched " + p);
  process.exit(0);
}

const backup = p + ".v0.37.0.orig";
if (!fs.existsSync(backup)) fs.copyFileSync(p, backup);
fs.writeFileSync(p, s);
console.log("patched " + p + " (original backup: " + backup + ")");
