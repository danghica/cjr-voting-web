// Decode the actual SVG modules emitted by the browser helper with an independent decoder.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const jsQR = require('jsqr');
function element(tag) {
  return {tag, attrs:{}, children:[], setAttribute(k,v){this.attrs[k]=v;}, append(child){this.children.push(child);}, replaceChildren(...children){this.children=children;}};
}
const nodes = {'owner-qr':element('div'), 'vote-qr':element('div')};
const sandbox = vm.createContext({document:{getElementById:id=>nodes[id],createElementNS:(_,tag)=>element(tag)}});
vm.runInContext(fs.readFileSync('web/static/qrcode.js','utf8'), sandbox);
vm.runInContext(fs.readFileSync('web/static/link-qr.js','utf8'), sandbox);
const base = 'https://voting-production-cfb66b55.up.railway.app/s/_test-session-nonce-with-hyphens_';
const owner = base + '/owner#private-owner-token_With-Symbols-and-43chars_';
const vote = base + '/vote';
for (const [id, value] of [['owner-qr', owner],['vote-qr', vote]]) {
  sandbox.url = value; sandbox.id = id;
  vm.runInContext('renderLinkQR(id,url,"QR code for the link")', sandbox);
  const svg = nodes[id].children[0];
  assert.equal(svg.tag, 'svg');
  assert.equal(svg.attrs.role, 'img');
  assert.equal(svg.children[0].attrs.fill, '#fff');
  const size = Number(svg.attrs.viewBox.split(' ')[2]);
  const scale=5, width=size*scale;
  const pixels = new Uint8ClampedArray(width*width*4).fill(255);
  const path = svg.children[1].attrs.d;
  for (const match of path.matchAll(/M(\d+) (\d+)h1v1h-1z/g)) {
    const x=Number(match[1]), y=Number(match[2]);
    assert(x>=4 && y>=4 && x<size-4 && y<size-4, 'Four-module quiet zone');
    for (let dy=0;dy<scale;dy++) for (let dx=0;dx<scale;dx++) {
      const offset=((y*scale+dy)*width+x*scale+dx)*4;
      pixels[offset]=pixels[offset+1]=pixels[offset+2]=0;
    }
  }
  const decoded = jsQR(pixels,width,width);
  assert(decoded, 'QR must be scannable');
  assert.equal(decoded.data,value,'Decoded QR must match the complete displayed link');
  vm.runInContext('renderLinkQR(id,url,"QR code for the link")', sandbox);
  assert.equal(nodes[id].children[0], svg, 'Polling must not redraw unchanged links');
}
assert.notEqual(owner,vote);
console.log('Passed independent QR decoding for private owner and public voting links, including fragment, quiet zone and redraw caching.');
