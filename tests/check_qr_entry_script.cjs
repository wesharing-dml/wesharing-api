const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(require('node:path').resolve(__dirname, '../app/static/qr_entry.html'), 'utf8');
const template = html.split('<script>')[1].split('</script>')[0];
const appLink = 'https://open.example.invalid/entry/check-in';
const token = 'synthetic_QR_token_for_js_check_2026';
function run({hash='#qr_token='+token, secure=true, ua='Android', touches=0, dev=true}={}) {
  const nodes = Object.fromEntries(['card','title','description','steps','status','dev-notice','install-app','open-app','stores','ios-store','android-store','rescan'].map(id => [id, {
    hidden: ['install-app','dev-notice'].includes(id),
    classList: {add(value){this.value=value}},
    removeAttribute(key){delete this[key]},
  }]));
  nodes['ios-store'].href='https://apps.apple.com/app/id123';
  nodes['android-store'].href='https://play.google.com/store/apps/details?id=com.partner.app';
  nodes['open-app']['aria-disabled']='true';
  const calls=[];
  vm.runInNewContext(template.replace('__APP_LINK_JSON__',JSON.stringify(appLink)).replace('__IS_DEV_JSON__',JSON.stringify(dev)).replace('__BRAND_NAME_KO_JSON__',JSON.stringify('파트너')).replace('__APP_SCHEME_JSON__',JSON.stringify('partner')).replace('__ANDROID_PACKAGE_JSON__',JSON.stringify('com.partner.app')), {
    URL, URLSearchParams, navigator:{userAgent:ua,maxTouchPoints:touches},
    location:{hash,pathname:'/entry/check-in',origin:'https://scan.example.invalid'},
    window:{isSecureContext:secure}, history:{replaceState(...args){calls.push(args)}},
    document:{getElementById(id){assert.ok(nodes[id]);return nodes[id]}},
  });
  assert.equal(calls.length,1);
  assert.equal(calls[0][2],'/entry/check-in');
  return nodes;
}
const android=run();
const intent=android['open-app'].href;
assert.ok(intent.startsWith('intent://entry/check-in?qr_token='+token+'#Intent;scheme=partner;'));
assert.equal((intent.match(/#Intent;/g)||[]).length,1);
assert.ok(intent.includes('package=com.partner.app;'));
assert.ok(intent.endsWith(';end'));
const fallback=decodeURIComponent(intent.match(/S.browser_fallback_url=([^;]+)/)[1]);
assert.equal(fallback,'https://play.google.com/store/apps/details?id=com.partner.app');
assert.ok(!fallback.includes(token));
assert.equal(android['install-app'].href,android['android-store'].href);
assert.equal(android['stores'].hidden,true);
assert.equal(android['open-app']['aria-disabled'],undefined);
for(const ua of ['iPhone','iPad','iPod']) {
  const ios=run({ua});
  assert.equal(ios['open-app'].href,appLink+'#qr_token='+token);
  assert.equal(ios['open-app'].target,undefined);
  assert.equal(ios['install-app'].href,ios['ios-store'].href);
  assert.equal(ios['open-app'].rel,'noreferrer noopener');
}
assert.equal(run({ua:'Macintosh',touches:5})['install-app'].href,'https://apps.apple.com/app/id123');
for(const ua of ['Windows NT','Macintosh','Linux']) {
  const pc=run({ua});
  assert.equal(pc['open-app'].hidden,true);
  assert.equal(pc['open-app'].href,undefined);
  assert.equal(pc['stores'].hidden,false);
  assert.equal(pc.card.classList.value,'desktop');
}
for(const hash of ['', '#qr_token=<script>', '#qr_token='+token+'&qr_token='+token, '#qr_token='+encodeURIComponent('https://example.invalid'), '#qr_token=short', '#qr_token='+'a'.repeat(121)]) {
  assert.equal(run({hash})['open-app'].href,undefined);
}
assert.equal(run({secure:false})['open-app'].href,undefined);
assert.equal(run()['dev-notice'].hidden,false);
assert.equal(run({dev:false})['dev-notice'].hidden,true);
for(const forbidden of ['fetch(', 'localStorage', 'sessionStorage', 'setTimeout', 'wesharing://']) assert.ok(!template.includes(forbidden));
console.log('QR landing JavaScript: Android/iOS/desktop routing, token validation, tokenless fallback and DEV notice passed');
