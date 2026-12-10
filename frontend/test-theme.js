const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(__dirname + '/theme.js', 'utf8');
function test(initial, unavailable = false) {
  let ready, saved = initial;
  const buttons = [0, 1].map(() => ({attrs: {}, setAttribute(k, v) {this.attrs[k] = v;}, addEventListener(_, fn) {this.click = fn;}}));
  const document = {documentElement: {dataset: {}, style: {}}, querySelectorAll: () => buttons, addEventListener: (_, fn) => ready = fn};
  const localStorage = {getItem() {if (unavailable) throw Error('blocked'); return saved;}, setItem(_, value) {if (unavailable) throw Error('blocked'); saved = value;}};
  vm.runInNewContext(source, {document, localStorage, window: {addEventListener() {}}});
  ready();
  const expected = initial === 'dark' && !unavailable ? 'dark' : 'light';
  assert.strictEqual(document.documentElement.dataset.theme, expected);
  buttons[0].click();
  assert.strictEqual(document.documentElement.dataset.theme, expected === 'dark' ? 'light' : 'dark');
  assert.strictEqual(buttons[0].attrs['aria-pressed'], buttons[1].attrs['aria-pressed']);
  if (!unavailable) assert.strictEqual(saved, document.documentElement.dataset.theme);
}
test('dark'); test(null); test(null, true);
console.log('Theme preference and toggle checks passed');

(async () => {
  let onBridge, ready, stored;
  const button = {setAttribute() {}, addEventListener(_, fn) {this.click = fn;}};
  const document = {documentElement: {dataset: {}, style: {}}, querySelectorAll: () => [button], addEventListener(_, fn) {ready = fn;}};
  const window = {addEventListener(_, fn) {onBridge = fn;}};
  vm.runInNewContext(source, {document, window, localStorage: {getItem() {return null;}, setItem() {}}});
  ready();
  window.pywebview = {api: {get_theme: () => Promise.resolve('dark'), set_theme: (value) => {stored = value;}}};
  onBridge();
  await new Promise(resolve => setImmediate(resolve));
  assert.strictEqual(document.documentElement.dataset.theme, 'dark');
  button.click();
  assert.strictEqual(stored, 'light');
  console.log('Desktop theme persistence bridge checks passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
