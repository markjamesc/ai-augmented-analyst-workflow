"""Deterministic one-page test publisher for short ASCII conclusions."""
from gates import fragility
from gates.harness import evidence
from gates.harness.files import latest, read


def render(text):
    commands = ["BT /F1 11 Tf 45 745 Td"]
    for line in text.splitlines():
        literal = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"({literal}) Tj 0 -16 Td")
    stream = ("\n".join(commands) + "\nET\n").encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    start = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n"
    for n in offsets:
        pdf += b"%010d 00000 n \n" % n
    return pdf + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start


def publish(root, pdf):
    evidence.locked_snapshot(root, 5)
    lock = read(latest(root/"stage5", "lock.json"))
    text = fragility.locked_path(root, lock, "stage5/stage5_conclusion.md").read_text()
    if lock["mode"] == "SIMULATED":
        text = "SIMULATION\n" + text
    pdf.write_bytes(render(text))
    return text
