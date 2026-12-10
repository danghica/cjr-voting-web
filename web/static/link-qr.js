'use strict';
const renderedQRLinks = new WeakMap();

function renderLinkQR(containerId, url, label) {
  const container = document.getElementById(containerId);
  if (!container || !url || renderedQRLinks.get(container) === url) return;
  try {
    const code = qrcode(0, 'M');
    // Encode the full URL, including the private owner link's fragment.
    code.addData(url, 'Byte');
    code.make();
    const quietZone = 4;
    const modules = code.getModuleCount();
    const size = modules + quietZone * 2;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${size} ${size}`);
    svg.setAttribute('width', '256');
    svg.setAttribute('height', '256');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', label);
    svg.setAttribute('shape-rendering', 'crispEdges');
    const background = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    background.setAttribute('width', String(size));
    background.setAttribute('height', String(size));
    background.setAttribute('fill', '#fff');
    svg.append(background);
    const squares = [];
    for (let row = 0; row < modules; row++) {
      for (let col = 0; col < modules; col++) {
        if (code.isDark(row, col)) squares.push(`M${col + quietZone} ${row + quietZone}h1v1h-1z`);
      }
    }
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', squares.join(''));
    path.setAttribute('fill', '#000');
    svg.append(path);
    container.replaceChildren(svg);
    renderedQRLinks.set(container, url);
  } catch (error) {
    container.textContent = 'QR code unavailable. Use the link above.';
  }
}
