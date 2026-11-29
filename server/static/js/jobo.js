/* Jobo rig: a jointed SVG Jobo (shoulders, elbows, hands, hips, knees, sneakers) driven by
   keyframed joint angles. Modes: "breakdance" (toprock, drop, headspin, freeze, pop up),
   "rofl" (cracks up, falls over, rolls on his back kicking), "still" (standing, no motion).
   Markup comes from the jobo() macro in templates/_jobo.html. Tone rule: Jobo laughs at funny
   JOBS, never next to a visitor's own score. */
(function () {
  if (window.JoboRig) return;
  var J = ['tx', 'ty', 'r', 'sx', 'torso', 'head', 'uaL', 'faL', 'uaR', 'faR', 'thL', 'shL', 'thR', 'shR'];
  var REST = { uaL: 12, uaR: -12, sx: 1 };
  var PIV = { torso: [100, 140], head: [100, 88], uaL: [70, 102], faL: [70, 130], uaR: [130, 102],
              faR: [130, 130], thL: [88, 142], shL: [88, 176], thR: [112, 142], shR: [112, 176] };
  function P(o) {
    var p = {}; o = o || {};
    J.forEach(function (k) { p[k] = (k in o) ? o[k] : (k in REST ? REST[k] : 0); });
    p.face = o.face || 'smile';
    return p;
  }
  // [ms to reach this pose, pose]. The last pose matches the first so the loop is seamless.
  var STAND = { face: 'smile' };
  var SEQ = {
    breakdance: [
      [0, STAND],
      // toprock: bouncy steps, arms swinging
      [260, { ty: -4, uaL: 50, faL: 80, uaR: -20, faR: -30, thL: 8, thR: -28, shR: 40, head: -7, torso: -4, face: 'grin' }],
      [260, { ty: 2, uaL: 20, faL: 20, uaR: -55, faR: -85, thL: 28, shL: -40, thR: -6, head: 7, torso: 4, face: 'grin' }],
      [260, { ty: -4, uaL: 50, faL: 80, uaR: -20, faR: -30, thL: 8, thR: -28, shR: 40, head: -7, torso: -4, face: 'grin' }],
      [260, { ty: 2, uaL: 20, faL: 20, uaR: -55, faR: -85, thL: 28, shL: -40, thR: -6, head: 7, torso: 4, face: 'grin' }],
      // drop low (frog crouch)
      [300, { ty: 34, uaL: 40, faL: -20, uaR: -40, faR: 20, thL: 75, shL: -120, thR: -75, shR: 120, face: 'grin' }],
      // kick up into a headspin: upside down, legs in a V, spin by flipping across the body axis
      [320, { r: 180, ty: -58, uaL: 165, faL: 10, uaR: -165, faR: -10, thL: 32, thR: -32, face: 'cool' }],
      [170, { r: 180, ty: -58, sx: -1, uaL: 165, uaR: -165, thL: 32, thR: -32, face: 'cool' }],
      [170, { r: 180, ty: -58, sx: 1, uaL: 165, uaR: -165, thL: 32, thR: -32, face: 'cool' }],
      [170, { r: 180, ty: -58, sx: -1, uaL: 165, uaR: -165, thL: 32, thR: -32, face: 'cool' }],
      [170, { r: 180, ty: -58, sx: 1, uaL: 165, uaR: -165, thL: 32, thR: -32, face: 'cool' }],
      // freeze: tilted, one leg tucked, held
      [260, { r: 205, ty: -46, tx: -6, uaL: 170, faL: 0, uaR: -120, faR: -60, thL: 70, shL: -100, thR: -15, shR: 20, face: 'cool' }],
      [700, { r: 205, ty: -46, tx: -6, uaL: 170, faL: 0, uaR: -120, faR: -60, thL: 70, shL: -100, thR: -15, shR: 20, face: 'cool' }],
      // pop up, arms in a V
      [320, { ty: -16, uaL: 150, faL: 10, uaR: -150, faR: -10, thL: 10, thR: -10, face: 'laugh' }],
      [260, { ty: 0, uaL: 140, faL: 20, uaR: -140, faR: -20, face: 'laugh' }],
      [400, STAND]
    ],
    rofl: [
      [0, STAND],
      // cracks up: hands to belly, head shaking back
      [240, { uaL: 30, faL: -115, uaR: -30, faR: 115, head: -9, ty: 2, thL: 10, shL: -15, thR: -10, shR: 15, face: 'laugh' }],
      [180, { uaL: 26, faL: -105, uaR: -26, faR: 105, head: 9, ty: -2, face: 'laugh' }],
      [180, { uaL: 30, faL: -115, uaR: -30, faR: 115, head: -9, ty: 2, thL: 10, shL: -15, thR: -10, shR: 15, face: 'laugh' }],
      [180, { uaL: 26, faL: -105, uaR: -26, faR: 105, head: 9, ty: -2, face: 'laugh' }],
      // falls over onto his back
      [380, { r: -90, ty: 40, tx: 22, uaL: 30, faL: -110, uaR: -30, faR: 110, thL: 20, thR: -20, face: 'laugh' }],
      // rolls side to side, legs kicking
      [230, { r: -70, ty: 36, tx: 18, uaL: 60, faL: -60, uaR: -10, faR: 120, thL: -30, shL: 60, thR: 30, shR: -20, face: 'laugh' }],
      [230, { r: -112, ty: 42, tx: 28, uaL: 20, faL: -120, uaR: -60, faR: 60, thL: 30, shL: -20, thR: -30, shR: 60, face: 'laugh' }],
      [230, { r: -70, ty: 36, tx: 18, uaL: 60, faL: -60, uaR: -10, faR: 120, thL: -30, shL: 60, thR: 30, shR: -20, face: 'laugh' }],
      [230, { r: -112, ty: 42, tx: 28, uaL: 20, faL: -120, uaR: -60, faR: 60, thL: 30, shL: -20, thR: -30, shR: 60, face: 'laugh' }],
      [230, { r: -70, ty: 36, tx: 18, uaL: 60, faL: -60, uaR: -10, faR: 120, thL: -30, shL: 60, thR: 30, shR: -20, face: 'laugh' }],
      [230, { r: -112, ty: 42, tx: 28, uaL: 20, faL: -120, uaR: -60, faR: 60, thL: 30, shL: -20, thR: -30, shR: 60, face: 'laugh' }],
      // gets back up, still giggling
      [420, { ty: 0, uaL: 30, faL: -115, uaR: -30, faR: 115, face: 'laugh' }],
      [500, STAND]
    ],
    // stomp: the robot marching in, arms pumping, shades on
    stomp: [
      [0, { face: 'cool' }],
      [240, { ty: -7, uaL: 20, faL: 105, uaR: -55, faR: -25, thL: -6, thR: -14, shR: 18, head: -5, torso: -3, face: 'cool' }],
      [240, { ty: 0, uaL: 55, faL: 25, uaR: -20, faR: -105, thL: 14, shL: -18, thR: 6, head: 5, torso: 3, face: 'cool' }],
      [240, { ty: -7, uaL: 20, faL: 105, uaR: -55, faR: -25, thL: -6, thR: -14, shR: 18, head: -5, torso: -3, face: 'cool' }],
      [240, { ty: 0, uaL: 55, faL: 25, uaR: -20, faR: -105, thL: 14, shL: -18, thR: 6, head: 5, torso: 3, face: 'cool' }],
      [200, { face: 'cool' }]
    ],
    still: [[0, STAND]]
  };
  // the pose shown when motion is reduced
  var HOLD = { breakdance: 12, rofl: 7, stomp: 1, still: 0 };
  function ease(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }
  function lerp(a, b, t) {
    var o = {}; J.forEach(function (k) { o[k] = a[k] + (b[k] - a[k]) * t; });
    o.face = t < 0.5 ? a.face : b.face; return o;
  }
  function apply(svg, p) {
    var q = function (n) { return svg.querySelector('[data-j="' + n + '"]'); };
    q('root').setAttribute('transform', 'translate(' + p.tx.toFixed(2) + ' ' + p.ty.toFixed(2) + ') translate(100 140) rotate(' +
      p.r.toFixed(2) + ') scale(' + p.sx.toFixed(3) + ' 1) translate(-100 -140)');
    for (var k in PIV) { var g = q(k); if (g) g.setAttribute('transform', 'rotate(' + p[k].toFixed(2) + ' ' + PIV[k][0] + ' ' + PIV[k][1] + ')'); }
    if (svg._face !== p.face) {
      svg._face = p.face;
      svg.setAttribute('data-face', p.face);
    }
  }
  function compile(mode) {
    var raw = SEQ[mode] || SEQ.still, out = [], t = 0;
    raw.forEach(function (s) { t += s[0]; out.push({ t: t, p: P(s[1]) }); });
    return { keys: out, total: t };
  }
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function play(svg, mode) {
    mode = mode || svg.getAttribute('data-mode') || 'still';
    svg.setAttribute('data-mode', mode);
    var seq = compile(mode);
    if (reduce || seq.total === 0) { apply(svg, seq.keys[HOLD[mode] || 0].p); return; }
    svg._t0 = null; svg._seq = seq;
    if (!svg._running) { svg._running = true; requestAnimationFrame(function f(now) { tick(svg, now); if (svg._running) requestAnimationFrame(f); }); }
  }
  function tick(svg, now) {
    if (svg._paused) { svg._t0 = null; return; }
    var seq = svg._seq; if (!seq) return;
    if (svg._t0 == null) svg._t0 = now - (svg._elapsed || 0);
    var e = (now - svg._t0) % seq.total; svg._elapsed = e;
    var k = seq.keys, i = 1; while (i < k.length - 1 && k[i].t < e) i++;
    var a = k[i - 1], b = k[i], span = b.t - a.t;
    apply(svg, lerp(a.p, b.p, span > 0 ? ease(Math.min(1, (e - a.t) / span)) : 1));
  }
  function init(root) {
    (root || document).querySelectorAll('svg.jobo-rig:not([data-ready])').forEach(function (svg) {
      svg.setAttribute('data-ready', '1');
      apply(svg, P(STAND));
      play(svg);
      if ('IntersectionObserver' in window) {   // pause off-screen to save battery
        new IntersectionObserver(function (es) { es.forEach(function (x) { svg._paused = !x.isIntersecting; }); }).observe(svg);
      }
    });
  }
  // Freeze on keyframe i of a mode (for checking poses).
  function pose(svg, mode, i) { svg._running = false; svg._seq = null; apply(svg, compile(mode).keys[i].p); }
  window.JoboRig = { play: play, init: init, pose: pose };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { init(); });
  else init();
})();
