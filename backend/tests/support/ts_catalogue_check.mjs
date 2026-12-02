// Runs ARKA's own catalogue code (read-only import) on documents given on stdin.
// Node >= 22.7 with --experimental-transform-types. The module path comes from ARKA_CATALOGUE_TS.
//   {"mode":"hash","texts":["<json text>", ...]}                          -> {"hashes":[...], "canonical":[...]}
//   {"mode":"verify","document":{...},"pin":{...},"expected":["Column"]}  -> {"ok":true,...} | {"ok":false,"error":"..."}
import { readFileSync } from 'node:fs';

const arka = await import(process.env.ARKA_CATALOGUE_TS);
const input = JSON.parse(readFileSync(0, 'utf8'));

if (input.mode === 'hash') {
  const docs = input.texts.map((text) => JSON.parse(text));
  const hashes = await Promise.all(docs.map((doc) => arka.hashCatalogue(doc)));
  console.log(JSON.stringify({ hashes, canonical: docs.map((doc) => arka.canonicalJson(doc)) }));
} else if (input.mode === 'verify') {
  try {
    const result = await arka.verifyAgainstPin(input.document, input.pin, input.expected);
    console.log(JSON.stringify({ ok: true, result }));
  } catch (error) {
    console.log(JSON.stringify({ ok: false, error: String(error?.message ?? error) }));
  }
} else {
  throw new Error('unknown mode');
}
