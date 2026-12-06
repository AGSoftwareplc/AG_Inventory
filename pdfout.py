"""A very small PDF writer (no extra packages): A4 pages with text, lines, boxes and a logo.

Used for proposals that are sent to customers by e-mail, messaging apps or printed.
Text uses the built-in Helvetica font (Latin letters); other characters are shown as '?'.
Coordinates are in points from the TOP-left corner of the page (1 cm = 28.35 points).
"""
import struct
import zlib

A4 = (595.28, 841.89)
_W = {
    False: [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
            556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278,
            500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469,
            556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500,
            278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584],
    True: [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556,
           556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278,
           556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584,
           556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556,
           333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584],
}
_SWAP = {'–': '-', '—': '-', '−': '-', '‘': "'", '’': "'", '“': '"', '”': '"',
         '•': '-', ' ': ' ', '…': '...'}


def clean(s):
    """Text the built-in font can show (Latin-1); anything else becomes '?'."""
    s = ''.join(_SWAP.get(ch, ch) for ch in str(s if s is not None else ''))
    return s.encode('latin-1', 'replace').decode('latin-1')


def width(s, size, bold=False):
    w = _W[bold]
    return sum(w[ord(c) - 32] if 32 <= ord(c) < 127 else 556 for c in clean(s)) * size / 1000.0


def wrap(s, size, maxw, bold=False):
    """Split text into lines that fit maxw (keeps the line breaks that are in the text)."""
    out = []
    for para in clean(s).replace('\r', '').split('\n'):
        line = ''
        for word in para.split(' '):
            trial = (line + ' ' + word) if line else word
            if width(trial, size, bold) <= maxw or not line:
                line = trial
                while width(line, size, bold) > maxw and len(line) > 1:  # one very long word: cut it
                    cut = len(line)
                    while cut > 1 and width(line[:cut], size, bold) > maxw:
                        cut -= 1
                    out.append(line[:cut])
                    line = line[cut:]
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


def _esc(s):
    return clean(s).replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


class PDF:
    def __init__(self, title=''):
        self.W, self.H = A4
        self.title = title
        self.pages, self.images = [], []
        self.add_page()

    def add_page(self):
        self.pages.append([])
        self.cur = self.pages[-1]

    def _c(self, color):
        return '%.3f %.3f %.3f' % color

    def text(self, x, y, s, size=10, bold=False, align='left', color=(0, 0, 0)):
        """Text with its baseline at y (from the top)."""
        s = clean(s)
        if align == 'right':
            x -= width(s, size, bold)
        elif align == 'center':
            x -= width(s, size, bold) / 2
        self.cur.append('BT %s rg /%s %.1f Tf %.2f %.2f Td (%s) Tj ET' % (
            self._c(color), 'F2' if bold else 'F1', size, x, self.H - y, _esc(s)))

    def line(self, x1, y1, x2, y2, w=0.5, color=(0.75, 0.75, 0.75)):
        self.cur.append('%s RG %.2f w %.2f %.2f m %.2f %.2f l S' % (self._c(color), w, x1, self.H - y1, x2, self.H - y2))

    def rect(self, x, y, w, h, fill=(0.94, 0.95, 0.97)):
        self.cur.append('%s rg %.2f %.2f %.2f %.2f re f' % (self._c(fill), x, self.H - y - h, w, h))

    def image(self, data, x, y, max_w, max_h):
        """A PNG or JPEG picture fitted into the box; returns the width used (0 if the file cannot be read)."""
        try:
            img = _jpeg(data) if data[:2] == b'\xff\xd8' else _png(data)
        except Exception:  # an unusual picture file: leave the logo out rather than fail
            img = None
        if not img:
            return 0
        scale = min(max_w / img['w'], max_h / img['h'])
        w, h = img['w'] * scale, img['h'] * scale
        self.images.append(img)
        self.cur.append('q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q' % (w, h, x, self.H - y - h, len(self.images)))
        return w

    def output(self):
        objs = []  # object bodies; object n is objs[n-1]

        def add(body):
            objs.append(body)
            return len(objs)

        add(None)  # 1: catalog
        add(None)  # 2: pages
        f1 = add(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
        f2 = add(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>')
        xobj = []
        for i, img in enumerate(self.images, 1):
            smask = ''
            if img.get('alpha') is not None:
                sm = add(_stream('/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray '
                                 '/BitsPerComponent 8 /Filter /FlateDecode' % (img['w'], img['h']), img['alpha']))
                smask = ' /SMask %d 0 R' % sm
            n = add(_stream('/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent %d '
                            '/Filter /%s%s%s' % (img['w'], img['h'], img['cs'], img['bpc'], img['filter'],
                                                 img.get('parms', ''), smask), img['data']))
            xobj.append('/Im%d %d 0 R' % (i, n))
        res = ('<< /Font << /F1 %d 0 R /F2 %d 0 R >> /XObject << %s >> >>' % (f1, f2, ' '.join(xobj))).encode()
        kids = []
        for ops in self.pages:
            c = add(_stream('/Filter /FlateDecode', zlib.compress('\n'.join(ops).encode('latin-1'))))
            kids.append(add(b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources %s /Contents %d 0 R >>'
                            % (self.W, self.H, res, c)))
        objs[0] = b'<< /Type /Catalog /Pages 2 0 R >>'
        objs[1] = ('<< /Type /Pages /Count %d /Kids [%s] >>' % (len(kids), ' '.join('%d 0 R' % k for k in kids))).encode()
        info = add(('<< /Title (%s) /Producer (Mizan Smart Business) >>' % _esc(self.title)).encode('latin-1'))
        out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
        offsets = []
        for n, body in enumerate(objs, 1):
            offsets.append(len(out))
            out += b'%d 0 obj\n' % n + body + b'\nendobj\n'
        xref = len(out)
        out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
        for o in offsets:
            out += b'%010d 00000 n \n' % o
        out += b'trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, info, xref)
        return bytes(out)


def _stream(dict_text, data):
    return b'<< ' + dict_text.encode() + b' /Length %d >>\nstream\n' % len(data) + data + b'\nendstream'


def _jpeg(data):
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        size = struct.unpack('>H', data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack('>HH', data[i + 5:i + 9])
            comps = data[i + 9]
            cs = {1: '/DeviceGray', 3: '/DeviceRGB', 4: '/DeviceCMYK'}.get(comps)
            return cs and {'w': w, 'h': h, 'cs': cs, 'bpc': 8, 'filter': 'DCTDecode', 'data': data}
        i += 2 + size
    return None


def _png(data):
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        return None
    pos, idat, plte, trns = 8, b'', b'', None
    while pos < len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b'IHDR':
            w, h, depth, ctype, _c, _f, interlace = struct.unpack('>IIBBBBB', body)
        elif kind == b'PLTE':
            plte = body
        elif kind == b'tRNS':
            trns = body
        elif kind == b'IDAT':
            idat += body
        pos += 12 + n
    if interlace or depth > 8 or (depth < 8 and ctype != 3):
        return None
    colors = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    if ctype in (0, 2) or (ctype == 3 and trns is None):  # no transparency: the PNG data can be used as it is
        cs = {0: '/DeviceGray', 2: '/DeviceRGB'}.get(ctype) or \
            '[/Indexed /DeviceRGB %d <%s>]' % (len(plte) // 3 - 1, plte.hex())
        return {'w': w, 'h': h, 'cs': cs, 'bpc': depth, 'filter': 'FlateDecode', 'data': idat,
                'parms': ' /DecodeParms << /Predictor 15 /Colors %d /BitsPerComponent %d /Columns %d >>'
                         % (colors, depth, w)}
    # transparency: decode the pixels and split colour and alpha (the alpha becomes a soft mask)
    rows = _unfilter(zlib.decompress(idat), w, h, max(1, colors * depth // 8), (w * colors * depth + 7) // 8)
    rgb, alpha = bytearray(), bytearray()
    if ctype == 3:
        pal = [plte[i:i + 3] for i in range(0, len(plte), 3)]
        tr = list(trns) + [255] * (256 - len(trns))
        per = 8 // depth
        for r in rows:
            for x in range(w):
                byte = r[x // per]
                idx = (byte >> (8 - depth * (x % per + 1))) & ((1 << depth) - 1)
                rgb += pal[idx] if idx < len(pal) else b'\0\0\0'
                alpha.append(tr[idx])
        cs = '/DeviceRGB'
    else:
        step = colors
        for r in rows:
            for x in range(0, w * step, step):
                rgb += r[x:x + step - 1]
                alpha.append(r[x + step - 1])
        cs = '/DeviceGray' if ctype == 4 else '/DeviceRGB'
    return {'w': w, 'h': h, 'cs': cs, 'bpc': 8, 'filter': 'FlateDecode', 'data': zlib.compress(bytes(rgb)),
            'alpha': zlib.compress(bytes(alpha))}


def _unfilter(raw, w, h, bpp, stride):
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(h):
        ft = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if ft == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif ft == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif ft == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif ft == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line
    return rows
