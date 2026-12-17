"""Minimal dependency-free PDF writer (real PDF bytes, one page, Helvetica)."""

def _esc(s):
    return str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") \
                 .encode("latin-1", "replace").decode("latin-1")

def make_pdf(title, lines):
    content = ["BT /F1 16 Tf 50 800 Td (%s) Tj ET" % _esc(title)]
    y = 770
    for line in lines:
        size = 12 if line.startswith("## ") else 10
        text = line[3:] if line.startswith("## ") else line
        content.append("BT /F1 %d Tf 50 %d Td (%s) Tj ET" % (size, y, _esc(text)))
        y -= 18 if size == 12 else 15
        if y < 50:
            break
    stream = "\n".join(content).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)
