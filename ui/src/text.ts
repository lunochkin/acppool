// A question as an agent asks it, read into its context, lettered options and a recommendation, as
// acppool.needs.options reads them on the server; and a text's lead sentence.

export interface QuestionParts { lead: string; options: { key: string; text: string }[]; rec: string | null; tail: string }

// the first sentence, and the rest with its paragraph breaks kept
export function splitLead(body: string): [string, string] {
  const [first, ...more] = body.trim().split(/\n\s*\n/);
  const text = first.replace(/\s+/g, " ").trim();
  const m = text.match(/^(.+?[.!?])\s(.*)$/);
  const [lead, tail] = m ? [m[1], m[2]] : [text, ""];
  return [lead, [tail, ...more].filter((x) => x.trim()).join("\n\n")];
}

// a question as context, lettered options and a recommendation: given so as the `ask` tool's `options`, or read from "(A) … (B) …" in its text
export function questionParts(q: { text: string; options?: string[]; recommend?: string | null }): QuestionParts {
  // an agent may letter its options itself ("A: …", "(A) …"); the board letters them, so that goes
  if (q.options?.length) return { lead: q.text, options: q.options.map((text, i) => ({ key: String.fromCharCode(65 + i),
    text: text.replace(new RegExp(`^\\(?${String.fromCharCode(65 + i)}[).:]\\s*`), "") })), rec: q.recommend || null, tail: "" };
  const text = q.text;
  // inline "(A) … (B) …", else one per line: "A: …", "A) …", "A (recommended): …"
  const run = (re: RegExp) => { const seq: RegExpMatchArray[] = []; for (const m of text.matchAll(re)) if (m[1].charCodeAt(0) - 65 === seq.length) seq.push(m); return seq; };
  let seq = run(/(?:^|\s)\(([A-H])\)\s/g);
  if (seq.length < 2) seq = run(/(?:^|\n)[ \t]*([A-H])(?:[ \t]*\((?:recommended|rec\.?)\))?[ \t]*[:).][ \t]/gi);
  if (seq.length < 2) return { lead: text, options: [], rec: null, tail: "" };
  const options = seq.map((m, i) => ({ key: m[1].toUpperCase(), text: text.slice(m.index! + m[0].length, i + 1 < seq.length ? seq[i + 1].index : undefined).trim() }));
  const marked = seq.find((m) => /recommended|rec\b/i.test(m[0]));
  const last = options[options.length - 1], cut = last.text.search(/\s(?:I(?:'d)? recommend|Recommend(?:ation)?:?)\s/i);
  const tail = cut >= 0 ? last.text.slice(cut).trim() : "";
  if (cut >= 0) last.text = last.text.slice(0, cut).trim();
  const rec = (marked && marked[1].toUpperCase()) || tail.match(/recommend(?:ation)?:?\s+\(?([A-H])\)?(?![a-z])/i)?.[1]?.toUpperCase() || null;
  return { lead: text.slice(0, seq[0].index).trim(), options, rec, tail };
}
