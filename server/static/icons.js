/* Nimbus icon set — original SVGs in a Netflix-like visual language.
   window.NimbusIcons.icon(name,{size,cls})  -> SVG string
   window.NimbusIcons.rating(cert,{size})    -> SVG string (BBFC-style badge)
   window.NimbusIcons.ratingLabel(cert)      -> normalised label ("15", "PG"...) or raw
   window.NimbusIcons.badge(kind)            -> HTML for HD / 4K / AD / CC badges
   window.NimbusIcons.button(name,{variant,label,size,title,attrs}) -> HTML
   window.NimbusIcons.top10()                -> HTML for TOP 10 corner badge
   window.NimbusIcons.list()                 -> icon names
*/
(function () {
  'use strict';
  // All icons are drawn on a 24x24 grid. Stroke icons use currentColor.
  var S = 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"';
  var F = 'fill="currentColor"';
  var P = {
    play: '<path ' + F + ' d="M7 4.2v15.6c0 .8.9 1.3 1.6.8l12-7.8c.6-.4.6-1.3 0-1.7l-12-7.8C7.9 2.9 7 3.4 7 4.2z"/>',
    pause: '<rect ' + F + ' x="5.5" y="4" width="4.5" height="16" rx="1"/><rect ' + F + ' x="14" y="4" width="4.5" height="16" rx="1"/>',
    plus: '<path ' + S + ' d="M12 4.5v15M4.5 12h15"/>',
    check: '<path ' + S + ' d="M4.5 12.5l5 5 10-11"/>',
    thumbsUp: '<path ' + S + ' d="M7 10.5v9H4.5a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1H7zM7 10.5l3.6-6.3c.4-.7 1.2-1 1.9-.7 1 .4 1.5 1.5 1.2 2.5L13 9.5h5.6c1.3 0 2.3 1.2 2 2.5l-1.4 6.2c-.2 1-1.1 1.8-2.1 1.8H7"/>',
    thumbsDown: '<path ' + S + ' d="M7 13.5v-9H4.5a1 1 0 0 0-1 1v7a1 1 0 0 0 1 1H7zM7 13.5l3.6 6.3c.4.7 1.2 1 1.9.7 1-.4 1.5-1.5 1.2-2.5L13 14.5h5.6c1.3 0 2.3-1.2 2-2.5l-1.4-6.2c-.2-1-1.1-1.8-2.1-1.8H7"/>',
    love: '<path ' + S + ' d="M5.5 12v7.5H3.5a.8.8 0 0 1-.8-.8v-5.9c0-.4.4-.8.8-.8h2zM5.5 12l2.7-4.8c.3-.6 1-.8 1.6-.5.8.3 1.2 1.2 1 2l-.5 2.1h4.2c1 0 1.8 1 1.6 2l-1 4.9c-.2.8-.9 1.4-1.7 1.4H5.5"/><path ' + S + ' d="M12.6 6.3l1.9-3.4c.3-.6 1-.8 1.6-.5.8.3 1.2 1.2 1 2l-.5 2.1h2.9c1 0 1.8 1 1.6 2l-1 4.9c-.2.8-.9 1.4-1.7 1.4h-1.2"/>',
    chevronDown: '<path ' + S + ' d="M5.5 9l6.5 6.5L18.5 9"/>',
    chevronUp: '<path ' + S + ' d="M5.5 15l6.5-6.5 6.5 6.5"/>',
    chevronRight: '<path ' + S + ' d="M9 5.5l6.5 6.5L9 18.5"/>',
    chevronLeft: '<path ' + S + ' d="M15 5.5L8.5 12l6.5 6.5"/>',
    close: '<path ' + S + ' d="M6 6l12 12M18 6L6 18"/>',
    info: '<circle ' + S + ' cx="12" cy="12" r="9"/><path ' + S + ' d="M12 11v5.5"/><circle ' + F + ' cx="12" cy="7.8" r="1.25"/>',
    mute: '<path ' + S + ' d="M4 9.5h3.2L12 5.2v13.6l-4.8-4.3H4a.8.8 0 0 1-.8-.8v-3.4c0-.4.4-.8.8-.8z"/><path ' + S + ' d="M16 9.5l5 5M21 9.5l-5 5"/>',
    unmute: '<path ' + S + ' d="M4 9.5h3.2L12 5.2v13.6l-4.8-4.3H4a.8.8 0 0 1-.8-.8v-3.4c0-.4.4-.8.8-.8z"/><path ' + S + ' d="M15.5 9a4.2 4.2 0 0 1 0 6M18.3 6.3a8 8 0 0 1 0 11.4"/>',
    replay: '<path ' + S + ' d="M4.5 12a7.5 7.5 0 1 0 2.3-5.4"/><path ' + S + ' d="M4.5 4v4.5H9"/>',
    search: '<circle ' + S + ' cx="10.5" cy="10.5" r="6.5"/><path ' + S + ' d="M15.5 15.5L20.5 20.5"/>',
    bell: '<path ' + S + ' d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15l1.5-2z"/><path ' + S + ' d="M10 20.5a2.2 2.2 0 0 0 4 0"/>',
    download: '<path ' + S + ' d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>',
    edit: '<path ' + S + ' d="M15.5 4.5l4 4L9 19H5v-4L15.5 4.5z"/><path ' + S + ' d="M13.5 6.5l4 4"/>',
    folder: '<path ' + S + ' d="M3.5 7.5c0-.8.7-1.5 1.5-1.5h4.3l2 2.2H19c.8 0 1.5.7 1.5 1.5v8.3c0 .8-.7 1.5-1.5 1.5H5c-.8 0-1.5-.7-1.5-1.5V7.5z"/>',
    subtitles: '<rect ' + S + ' x="3" y="5.5" width="18" height="13" rx="2"/><path ' + S + ' d="M6.5 11.5h4M12.5 11.5h5M6.5 15h7M15.5 15h2"/>',
    audio: '<path ' + S + ' d="M4 13v-1a8 8 0 0 1 16 0v1"/><rect ' + S + ' x="3.5" y="13" width="4" height="6.5" rx="1.5"/><rect ' + S + ' x="16.5" y="13" width="4" height="6.5" rx="1.5"/>',
    fullscreen: '<path ' + S + ' d="M4 9V4.5h4.5M15.5 4.5H20V9M20 15v4.5h-4.5M8.5 19.5H4V15"/>',
    exitFullscreen: '<path ' + S + ' d="M8.5 4v4.5H4M20 8.5h-4.5V4M15.5 20v-4.5H20M4 15.5h4.5V20"/>',
    back10: '<path ' + S + ' d="M5 12a7.5 7.5 0 1 0 2.3-5.4"/><path ' + S + ' d="M5 3.8v4.5h4.5"/><text x="12.6" y="15.3" font-family="-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif" font-size="7.2" font-weight="700" text-anchor="middle" fill="currentColor">10</text>',
    forward10: '<path ' + S + ' d="M19 12a7.5 7.5 0 1 1-2.3-5.4"/><path ' + S + ' d="M19 3.8v4.5h-4.5"/><text x="11.4" y="15.3" font-family="-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif" font-size="7.2" font-weight="700" text-anchor="middle" fill="currentColor">10</text>',
    episodes: '<rect ' + S + ' x="6.5" y="8.5" width="14" height="10" rx="1.5"/><path ' + S + ' d="M4 15.5V7c0-.8.7-1.5 1.5-1.5H17"/>',
    nextEpisode: '<path ' + F + ' d="M4.5 5.2v13.6c0 .8.9 1.2 1.5.7l9-6.8c.5-.4.5-1.1 0-1.5l-9-6.8c-.6-.5-1.5-.1-1.5.8z"/><rect ' + F + ' x="17" y="4.5" width="2.8" height="15" rx="1"/>',
    settings: '<circle ' + S + ' cx="12" cy="12" r="3"/><path ' + S + ' d="M12 2.8v2.4M12 18.8v2.4M21.2 12h-2.4M5.2 12H2.8M18.5 5.5l-1.7 1.7M7.2 16.8l-1.7 1.7M18.5 18.5l-1.7-1.7M7.2 7.2L5.5 5.5"/>',
    share: '<path ' + S + ' d="M12 15V4M7.5 8.5L12 4l4.5 4.5M5 13v5.5c0 .8.7 1.5 1.5 1.5h11c.8 0 1.5-.7 1.5-1.5V13"/>',
    trash: '<path ' + S + ' d="M4.5 7h15M9.5 7V4.8h5V7M6.5 7l1 12.5c0 .6.5 1 1 1h7c.5 0 1-.4 1-1l1-12.5"/>',
    home: '<path ' + S + ' d="M4 11l8-6.5 8 6.5v8.5c0 .5-.4 1-1 1h-4.5v-6h-5v6H5c-.6 0-1-.5-1-1V11z"/>',
    speed: '<path ' + S + ' d="M4 17a8 8 0 1 1 16 0"/><path ' + S + ' d="M12 17l4-5"/>',
    grid: '<rect ' + S + ' x="4" y="4" width="6.5" height="6.5" rx="1.2"/><rect ' + S + ' x="13.5" y="4" width="6.5" height="6.5" rx="1.2"/><rect ' + S + ' x="4" y="13.5" width="6.5" height="6.5" rx="1.2"/><rect ' + S + ' x="13.5" y="13.5" width="6.5" height="6.5" rx="1.2"/>',
    filter: '<path ' + S + ' d="M4 6h16M7 12h10M10 18h4"/>',
    sound: '<path ' + S + ' d="M4 9.5h3.2L12 5.2v13.6l-4.8-4.3H4a.8.8 0 0 1-.8-.8v-3.4c0-.4.4-.8.8-.8z"/><path ' + S + ' d="M15.5 9a4.2 4.2 0 0 1 0 6"/>',
    user: '<circle ' + S + ' cx="12" cy="8.5" r="4"/><path ' + S + ' d="M4.5 20a7.5 7.5 0 0 1 15 0"/>',
    sync: '<path ' + S + ' d="M19.5 9A8 8 0 0 0 5 7.5M4.5 15A8 8 0 0 0 19 16.5"/><path ' + S + ' d="M5 3.5v4h4M19 20.5v-4h-4"/>'
  };
  P.add = P.plus; P.added = P.check; P.like = P.thumbsUp; P.dislike = P.thumbsDown;
  P.more = P.chevronDown; P.x = P.close; P.volume = P.unmute; P.finder = P.folder; P.cc = P.subtitles;

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]; }); }

  function icon(name, o) {
    o = o || {};
    var body = P[name];
    if (!body) { body = P.info; }
    var sz = o.size || 24;
    return '<svg class="ni ni-' + esc(name) + (o.cls ? ' ' + esc(o.cls) : '') + '" width="' + sz + '" height="' + sz + '" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' + body + '</svg>';
  }

  // ---------- Ratings (BBFC-style, as Netflix UK shows them) ----------
  // Numerals/letters are vector paths (Inter Bold, OFL) so they render identically everywhere.
  var GLY = {"cap":1490,"g":{"0":[1381,"M690 1510C1068 1510 1287 1229 1287 746C1287 264 1066 -20 690 -20C315 -20 94 264 94 746C94 1229 314 1510 690 1510ZM690 1257C506 1257 405 1073 405 746C405 419 507 232 690 232C874 232 976 418 976 746C976 1073 874 1257 690 1257Z"],"1":[883,"M749 0H422L93 231V510L434 269H444V1490H749Z"],"2":[1290,"M124 1490H1178V1239H548V1228L773 1006C1078 725 1158 587 1158 420C1158 162 948 -20 633 -20C324 -20 110 167 110 457H402C402 312 492 224 631 224C764 224 862 306 862 439C862 559 787 643 652 775L124 1270Z"],"3":[1322,"M659 1510C991 1510 1228 1327 1228 1073C1228 888 1112 755 895 726V715C1060 683 1174 565 1174 398C1174 165 970 -20 664 -20C361 -20 132 158 128 413H422C425 297 532 224 662 224C791 224 878 302 878 417C878 536 777 617 632 617H494V844H632C805 844 910 930 910 1053C910 1174 807 1257 660 1257C519 1257 411 1184 406 1072H99C103 1331 335 1510 659 1510Z"],"4":[1385,"M101 1225H814V1490H1107V1225H1293V979H1107V0H724L101 984ZM820 979H409V967L808 336H820Z"],"5":[1309,"M664 1510C991 1510 1215 1295 1215 995C1215 709 1017 505 748 505C619 505 507 557 454 629H446L485 252H1133V0H232L160 782L434 830C480 771 569 732 658 732C811 732 919 843 919 1002C919 1160 813 1268 664 1268C536 1268 432 1189 426 1072H129C135 1327 358 1510 664 1510Z"],"6":[1330,"M684 1510C1013 1510 1237 1293 1237 992C1237 712 1041 511 778 511C615 511 471 589 404 719H394C394 425 498 243 695 243C813 243 896 308 921 413H1221C1191 168 988 -20 695 -20C329 -20 94 279 94 780C94 1326 381 1510 684 1510ZM682 1268C534 1268 425 1148 425 1001C425 855 538 734 684 734C832 734 940 850 940 1000C940 1152 829 1268 682 1268Z"],"7":[1191,"M177 1490H494L1116 256V0H75V252H797V262Z"],"8":[1333,"M666 1510C999 1510 1240 1332 1240 1090C1240 904 1096 750 919 720V711C1074 678 1185 543 1185 380C1185 151 964 -20 666 -20C367 -20 148 150 148 380C148 543 256 678 415 711V720C233 750 94 904 94 1090C94 1332 332 1510 666 1510ZM666 1284C512 1284 411 1194 411 1066C411 934 518 840 666 840C813 840 921 935 921 1066C921 1195 819 1284 666 1284ZM666 616C538 616 446 532 446 413C446 293 536 213 666 213C796 213 886 294 886 413C886 532 793 616 666 616Z"],"9":[1330,"M636 1512C1002 1512 1237 1211 1237 709C1237 164 949 -20 649 -22C318 -24 94 196 94 497C94 777 289 979 554 979C717 979 860 899 928 770H938C938 1065 832 1249 636 1249C518 1249 435 1181 411 1075H109C139 1322 342 1512 636 1512ZM647 755C499 755 391 640 391 489C391 339 502 222 649 222C798 222 907 343 907 487C907 634 794 755 647 755Z"],"U":[1499,"M750 1511C1118 1511 1365 1293 1365 967V0H1059V942C1059 1116 937 1241 750 1241C563 1241 440 1116 440 942V0H135V967C135 1293 379 1511 750 1511Z"],"P":[1327,"M135 1490H440V1003H709C1052 1003 1249 798 1249 503C1249 210 1055 0 716 0H135ZM440 757V252H659C846 252 934 353 934 503C934 653 846 757 660 757Z"],"G":[1537,"M795 1510C1169 1510 1438 1273 1438 882V696H818V928H1142C1137 1119 1009 1239 797 1239C558 1239 404 1060 404 744C404 428 563 251 793 251C959 251 1071 338 1113 480H1423C1381 186 1123 -20 788 -20C396 -20 94 264 94 747C94 1218 377 1510 795 1510Z"],"A":[1529,"M49 1490H386L497 1144H1026L1141 1490H1480L958 0H558ZM573 905 616 771C661 621 705 444 755 239C807 442 854 618 902 771L947 905Z"],"R":[1345,"M135 1490H440V958H680L964 1490H1302L985 909C1155 836 1249 689 1249 485C1249 192 1055 0 716 0H135ZM440 711V252H659C846 252 934 335 934 485C934 634 846 711 660 711Z"],"K":[1473,"M135 1490H440V1064L638 846L1061 1490H1422L849 645L1406 0H1033L668 428C569 548 500 642 435 746L440 407V0H135Z"],"D":[1479,"M659 1490C1112 1490 1385 1210 1385 744C1385 280 1112 0 664 0H135V1490ZM440 1227V263H646C931 263 1081 411 1081 744C1081 1079 931 1227 644 1227Z"],"H":[1530,"M135 1490H440V855H1089V1490H1395V0H1089V602H440V0H135Z"]}};
  var COLORS = {
    U: '#1e9a48', PG: '#f4b128', '12': '#ee8437', '12A': '#ee8437',
    '15': '#e1437b', '18': '#ca2d21', R18: '#1f3c97'
  };
  var MAP = {
    'G': 'U', 'TV-Y': 'U', 'TV-Y7': 'U', 'TV-G': 'U', 'U': 'U', 'UC': 'U', 'ALL': 'U', 'AL': 'U', 'TP': 'U', 'E': 'U',
    'PG': 'PG', 'TV-PG': 'PG', 'TV-Y7-FV': 'PG',
    'PG-13': '12A', '12A': '12A', 'TV-14': '12', '12': '12',
    'R': '15', '15': '15', 'M': '15', 'MA15+': '15',
    'NC-17': '18', 'TV-MA': '18', '18': '18', 'X': '18', 'R18+': '18', 'R18': 'R18'
  };
  function ratingLabel(cert) {
    if (cert == null) return '';
    var c = String(cert).trim().toUpperCase().replace(/\s+/g, '');
    if (!c || c === 'NR' || c === 'UNRATED' || c === 'NOTRATED') return '';
    if (MAP[c]) return MAP[c];
    var n = /^(?:FSK|PEGI|KT|EIRIN)?-?(\d{1,2})\+?$/.exec(c);
    if (n) {
      var a = +n[1];
      if (a <= 4) return 'U';
      if (a <= 9) return 'PG';
      if (a <= 13) return '12';
      if (a <= 16) return '15';
      return '18';
    }
    return String(cert).trim();
  }
  // Vector text: runs = [[string, capHeight]], centred on cx with caps spanning [top, top+cap].
  // track = extra spacing as a fraction of cap height (negative = tighter).
  function vtext(runs, cx, base, track, fill) {
    var parts = [], total = 0, i, j, r;
    for (i = 0; i < runs.length; i++) {
      r = runs[i]; var sc = r[1] / GLY.cap;
      for (j = 0; j < r[0].length; j++) {
        var gl = GLY.g[r[0][j]]; if (!gl) continue;
        if (parts.length) total += track * r[1];
        parts.push({ x: total, sc: sc, d: gl[1], top: base - r[1] });
        total += gl[0] * sc;
      }
    }
    var x0 = cx - total / 2, out = '';
    for (i = 0; i < parts.length; i++) {
      var p = parts[i];
      out += '<path transform="translate(' + (x0 + p.x).toFixed(2) + ' ' + p.top.toFixed(2) + ') scale(' + p.sc.toFixed(5) + ')" d="' + p.d + '"/>';
    }
    return '<g fill="' + (fill || '#fff') + '">' + out + '</g>';
  }
  // ring thickness hinted per rendered size (in CSS px), converted to viewBox units
  function ringPx(sz) { return sz <= 16 ? 1 : sz <= 20 ? 1.1 : sz <= 26 ? 1.25 : 1.45; }
  var gid = 0;
  function rating(cert, o) {
    o = o || {};
    var lab = ratingLabel(cert);
    if (!lab) return '';
    var sz = o.size || 22, title = '<title>Rated ' + esc(lab) + '</title>';
    var col = COLORS[lab], VB = 48, k = VB / sz, ring = ringPx(sz) * k, id = 'nir' + (++gid);
    var shade = '<defs><radialGradient id="' + id + '" cx="50%" cy="30%" r="75%">' +
      '<stop offset="0" stop-color="#fff" stop-opacity=".07"/><stop offset=".6" stop-color="#fff" stop-opacity="0"/>' +
      '<stop offset="1" stop-color="#000" stop-opacity=".1"/></radialGradient></defs>';
    if (lab === 'PG') {
      var W = 54, H = 48;
      // rounded triangle: outer white border shape, inner amber
      var tri = function (inset) {
        var t = 3 + inset, b = H - 2.2 - inset * 0.55, l = 2.6 + inset * 0.95, rr = W - 2.6 - inset * 0.95, cxp = W / 2, rad = 4.5;
        return 'M' + (cxp - rad * 0.55) + ' ' + (t + rad * 0.45) + 'Q' + cxp + ' ' + (t - 0.6) + ' ' + (cxp + rad * 0.55) + ' ' + (t + rad * 0.45) +
          'L' + (rr - rad * 0.2) + ' ' + (b - rad * 0.95) + 'Q' + (rr + 0.8) + ' ' + b + ' ' + (rr - rad * 1.1) + ' ' + b +
          'L' + (l + rad * 1.1) + ' ' + b + 'Q' + (l - 0.8) + ' ' + b + ' ' + (l + rad * 0.2) + ' ' + (b - rad * 0.95) + 'Z';
      };
      return '<svg class="ni-rating ni-rating-PG" width="' + Math.round(sz * W / H) + '" height="' + sz + '" viewBox="0 0 ' + W + ' ' + H + '" role="img">' + title + shade +
        '<path d="' + tri(-0.9) + '" fill="rgba(0,0,0,.35)"/>' +
        '<path d="' + tri(0) + '" fill="#fff"/>' +
        '<path d="' + tri(ring * 1.05) + '" fill="' + col + '"/>' +
        '<path d="' + tri(ring * 1.05) + '" fill="url(#' + id + ')"/>' +
        vtext([['PG', 14.6]], W / 2, 40.2, -0.03) + '</svg>';
    }
    if (col) {
      var cap = lab.length >= 3 ? 13.6 : 17.2, runs, track = -0.04;
      if (lab === '12A') runs = [['12', 16.2], ['A', 10]];
      else if (lab === 'R18') runs = [['R', 11.5], ['18', 15]];
      else runs = [[lab, lab.length === 1 ? 20.5 : cap]];
      var capMax = 0; for (var q = 0; q < runs.length; q++) capMax = Math.max(capMax, runs[q][1]);
      var R = VB / 2;
      return '<svg class="ni-rating ni-rating-' + esc(lab) + '" width="' + sz + '" height="' + sz + '" viewBox="0 0 ' + VB + ' ' + VB + '" role="img">' + title + shade +
        '<circle cx="24" cy="24" r="' + (R - 0.2) + '" fill="rgba(0,0,0,.35)"/>' +
        '<circle cx="24" cy="24" r="' + (R - 0.2 - 0.6 * k * 0.5) + '" fill="#fff"/>' +
        '<circle cx="24" cy="24" r="' + (R - 0.2 - 0.3 * k - ring) + '" fill="' + col + '"/>' +
        '<circle cx="24" cy="24" r="' + (R - 0.2 - 0.3 * k - ring) + '" fill="url(#' + id + ')"/>' +
        '<circle cx="24" cy="24" r="' + (R - 0.2 - 0.3 * k - ring - 0.35 * k) + '" fill="none" stroke="rgba(0,0,0,.1)" stroke-width="' + (0.7 * k) + '"/>' +
        vtext(runs, 24 + (lab === '12A' ? 0.3 : 0), 24 + capMax / 2, track) + '</svg>';
    }
    // unknown system: neutral outlined rounded box like Netflix's generic maturity box
    var s = String(lab).toUpperCase(), ok = true;
    for (var t = 0; t < s.length; t++) if (!GLY.g[s[t]]) ok = false;
    var w = Math.max(22, 9 + s.length * 7);
    var inner = ok ? vtext([[s, 9]], w / 2, 15.5, 0.02, 'rgba(255,255,255,.92)') :
      '<text x="' + (w / 2) + '" y="15" font-family="-apple-system,BlinkMacSystemFont,Helvetica,Arial,sans-serif" font-weight="700" font-size="11" text-anchor="middle" fill="#fff">' + esc(lab) + '</text>';
    return '<svg class="ni-rating ni-rating-other" width="' + Math.round(w * sz / 22) + '" height="' + sz + '" viewBox="0 0 ' + w + ' 22" role="img">' + title +
      '<rect x=".75" y=".75" width="' + (w - 1.5) + '" height="20.5" rx="3" fill="rgba(0,0,0,.25)" stroke="rgba(255,255,255,.45)" stroke-width="1.2"/>' + inner + '</svg>';
  }

  // HD / 4K / AD badges drawn as vectors: thin light-grey rounded border, bold slightly condensed letters
  function vbadge(str, o) {
    o = o || {};
    var h = o.size || 16, s = String(str).toUpperCase();
    var VBH = 20, cap = 9.4, sx = 0.92, adv = 0, t;
    for (t = 0; t < s.length; t++) { var gl = GLY.g[s[t]]; adv += (gl ? gl[0] : 1200) * cap / GLY.cap * sx; if (t) adv += 0.6; }
    var w = Math.round((adv + 11) * 10) / 10;
    var txt = '<g transform="translate(' + (w / 2) + ' 0) scale(' + sx + ' 1) translate(' + (-w / 2) + ' 0)">' + vtext([[s, cap]], w / 2, 10 + cap / 2, 0.6 / cap / sx, 'rgba(255,255,255,.88)') + '</g>';
    return '<svg class="ni-vbadge" width="' + (w * h / VBH).toFixed(1) + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + VBH + '" role="img"><title>' + esc(s) + '</title>' +
      '<rect x=".6" y=".6" width="' + (w - 1.2) + '" height="' + (VBH - 1.2) + '" rx="3.2" fill="none" stroke="rgba(255,255,255,.42)" stroke-width="1.2"/>' + txt + '</svg>';
  }
  function badge(kind, o) {
    var k = String(kind || '').toUpperCase();
    if (k === 'CC' || k === 'SUBTITLES' || k === 'SUBS') return '<span class="ni-badge ni-badge-cc" title="Subtitles available">' + icon('subtitles', { size: 18 }) + '</span>';
    if (k === 'UHD') k = '4K';
    var ok = true; for (var t = 0; t < k.length; t++) if (!GLY.g[k[t]]) ok = false;
    if (!k) k = 'HD';
    if (ok) return '<span class="ni-badge ni-badge-v ni-badge-' + esc(k.toLowerCase()) + '">' + vbadge(k, o) + '</span>';
    return '<span class="ni-badge">' + esc(k) + '</span>';
  }

  function button(name, o) {
    o = o || {};
    var v = o.variant || 'outline';
    var attrs = '';
    if (o.attrs) { for (var a in o.attrs) { if (Object.prototype.hasOwnProperty.call(o.attrs, a)) attrs += ' ' + esc(a) + '="' + esc(o.attrs[a]) + '"'; } }
    var title = o.title || o.label || name;
    var sizeCls = o.size ? ' ni-btn-' + esc(o.size) : '';
    if (o.label && (v === 'white' || v === 'grey' || v === 'pill')) {
      return '<button type="button" class="ni-pill ni-pill-' + esc(v === 'pill' ? 'grey' : v) + sizeCls + '" aria-label="' + esc(title) + '"' + attrs + '>' +
        icon(name, { size: 24 }) + '<span>' + esc(o.label) + '</span></button>';
    }
    return '<button type="button" class="ni-btn ni-btn-' + esc(v) + sizeCls + '" aria-label="' + esc(title) + '" title="' + esc(title) + '"' + attrs + '>' + icon(name) + '</button>';
  }

  function top10() {
    return '<span class="ni-top10" aria-label="Top 10"><span>TOP</span><b>10</b></span>';
  }
  function tabRecent(text) { return '<span class="ni-tab-recent">' + esc(text || 'Recently Added') + '</span>'; }
  function tabSplit(a, b) { return '<span class="ni-tab-split"><span>' + esc(a || 'New Episode') + '</span><span>' + esc(b || 'Watch Now') + '</span></span>'; }

  window.NimbusIcons = {
    icon: icon, rating: rating, ratingLabel: ratingLabel, badge: badge, button: button,
    top10: top10, tabRecent: tabRecent, tabSplit: tabSplit,
    list: function () { return Object.keys(P); }
  };
})();
