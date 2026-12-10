const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(__dirname + '/app.js', 'utf8');
const handler = source.slice(source.indexOf('loginForm.addEventListener("submit"'), source.indexOf('document.querySelector("#create-account-form")'));
const helper = source.slice(source.indexOf('function rememberDesktopSession('), source.indexOf('async function restoreDesktopSession()'));

async function run(api, readyLater = false) {
  let submit, shown = false, remembered = false, error = null, ready;
  const context = {
    window: {pywebview: {api}, addEventListener: (name, fn) => { if (name === 'pywebviewready') ready = fn; }},
    token: null,
    loginForm: {addEventListener: (_, fn) => submit = fn, reset() {}},
    FormData: class {get(name) {return name === 'email' ? 'user@example.test' : 'example-password';}},
    request: async () => ({access_token: 'test-session'}),
    sessionStorage: {setItem() {}}, sessionKey: 'session', loginError: {},
    setMessage: (_node, msg) => {if (msg) error = msg;},
    showDashboard: () => {shown = true;}, Promise,
  };
  vm.runInNewContext(helper + '\n' + handler, context);
  await submit({preventDefault() {}});
  assert.strictEqual(shown, true, 'successful login must show the dashboard');
  assert.strictEqual(error, null);
  if (readyLater) {
    assert.ok(ready, 'waits for bridge readiness');
    context.window.pywebview.api.remember_session = async () => { remembered = true; };
    ready();
    await Promise.resolve();
    assert.strictEqual(remembered, true);
  }
}
(async () => {
  await run({});
  await run({}, true);
  await run({remember_session() { throw new Error('vault failure'); }});
  await run({remember_session() { return new Promise(() => {}); }});
  console.log('Desktop login bridge tests passed');
})().catch((error) => {console.error(error); process.exitCode = 1;});
