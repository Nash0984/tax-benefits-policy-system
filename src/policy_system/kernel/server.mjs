// Answers one JSON request per line on stdin with one JSON reply per line on stdout,
// using the rules jawn release unpacked at argv[2]. It opens no port and calls no network.
// Request facts are never logged.
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

// Anything the library prints goes to stderr, so stdout holds replies only.
console.log = console.error;
console.info = console.error;

const root = process.argv[2];
const load = (path) => import(pathToFileURL(join(root, path)).href);
const { loadRuleService, readCatalogs, readRuleFiles } = await load('rule-lookup/rule-library.js');
const { RuleBook, RuleError } = await load('rule-engine/rule-book.js');

const service = loadRuleService({ root });
let book = null;
const ruleBook = () => {
  book ??= new RuleBook(readRuleFiles(root).map(({ rule }) => rule), {
    jurisdictionHierarchy: readCatalogs(root).jurisdictionHierarchy,
  });
  return book;
};

const operations = {
  release: () => service.release(),
  evaluate_rule: (args) => service.evaluateRule(args),
  evaluate_program: (args) => service.evaluateProgramDecision(args),
  missing_facts: ({ id, facts = {}, on }) => ruleBook().missingFacts(id, facts, on),
};

const failure = (error) => {
  if (error.status) return { status: error.status, code: error.code, message: error.message };
  if (error instanceof RuleError) {
    const code = error.code ?? 'rule_refused';
    return { status: code === 'unknown_rule' ? 404 : 422, code, message: error.message };
  }
  return { status: 500, code: 'kernel_error', message: error.message };
};

const send = (reply) => process.stdout.write(`${JSON.stringify(reply)}\n`);

send({ ready: true, release: service.release() });

for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  let id = null;
  try {
    const request = JSON.parse(line);
    id = request.id;
    if (!Object.hasOwn(operations, request.op)) {
      send({ id, ok: false, error: { status: 400, code: 'unknown_op', message: 'No such operation.' } });
      continue;
    }
    send({ id, ok: true, result: operations[request.op](request.args ?? {}) });
  } catch (error) {
    send({ id, ok: false, error: failure(error) });
  }
}
