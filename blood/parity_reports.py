"""Generated Access Lite and Analyze reports, imported by the Python and the Blood version.

`parity.py reports` runs this. Every file here is made up. Each group of files goes into its own
pair of databases, one file after another, so repeated and changed imports count too.
"""

import io
import json
import logging
import random
import re
import shutil
import subprocess
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from nea_ingest import access_lite_importer, fixture_generator, sefam_ble, sefam_parser
from pypdf import PdfReader, PdfWriter
from pypdf._codecs._codecs import LzwCodec
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table

PERIOD = [
    "SEFAM Access Lite Patient Summary Report", "Period: 01/11/2026 to 27/11/2026", "Average Usage: 6h 54m", "Total AHI: 2.9 /h",
    "Obstructive Apnea: 1.2", "95th Pressure: 10.2 cmH2O", "Median Leak: 0.08 L/s", "Leak 95th: 8.6 L/min", "Printed: 12/12/2026",
]
FRENCH = [
    "Rapport d'observance", "Du 01.11.2026 au 27.11.2026", "Durée moyenne : 6h 54min", "IAH : 2,9 /h", "Pression moyenne : 9,1",
    "Pression : 9,1 cmH₂O", "Pression 95 % : 11,4", "Fuites (L/s) : 0,08", "Fuites 95e percentile : 8,6 L/min", "Imprimé le 12.12.2026",
]
NIGHTS = ["Date Usage AHI Leak Pressure", "2026-11-25 7h 15m 4.5 0.7 12.1", "2026-11-26 07:10:30 3,5 4 5", "27/11/2026 6,5h 2.25", "28-11-2026 6 h 5 min 0 1,5"]


# CSV and text -------------------------------------------------------------------------------------

def csv_files():
    """Name, text and whether each case continues on the same database as the one before."""
    head = "Date,Usage,AHI"
    dashboard = (
        "Date,Source,Sessions,Usage hours,AHI,AHI excluding CH,OA count,CA count,OH count,CH count,Pressure median (cmH2O),"
        "Pressure 95 (cmH2O),Unintentional leak median (L/min),Unintentional leak 95 (L/min),Large leak (%)"
    )
    row = "2026-03-04,SD card,2,4,3.5,2.25,4,3,2,5,7.8,11.4,2.2,9.3,1.8"
    yield "units", [
        ("a.csv", "Date;Usage;AHI;OA;CA;Hypopnea;RERA;Pressure 95;Average Leaks (L/s)\n2026-11-28;7h 15m;2.4;1.1;0.4;0.9;0.2;9.6;0.06\n2026-11-29;6h 40m;1.8;0.7;0.3;0.8;0.1;9.1;0.05\n"),
        ("b.csv", "\ufeffJour;Durée;IAH/h;Pression 95 (cmH₂O);Fuites moy (L/s);Fuites 95 (L/min)\n27.11.2026;6h 15m;1,8;11,5;0,2;15,3\n28.11.2026;06:10:30;0;11,7;0,04;6,8\n"),
        ("c.csv", "Date;Usage (min);AHI;Large Leak %\n2026-11-13;12;1,5;0\n2026-11-14;25;;0\n2026-11-15;05:99;5;0\n2026-02-29;300;5;0\n2026-11-16;0;2;0\n2026-11-17;300;-3;0\n"),
        ("d.csv", "Date,Usage,OAHI,CAHI\n2026-01-03,6,2.1,0.5"),
        ("e.csv", f"{head},Leak,Leak 95,Pressure,Snore,FL runs,Min pressure,Max pressure\n2025-01-01,6,1,0.5 L/s,12 l / min,9 cmH2O,3 events/h,2 /h,4,15\n2025-01-02,6,1 /h,0.5L/S,7%,9cmh₂o,3 event / h,2,.5,\"15,5\"\n2025-01-03,6,1 x,,,,,,,\n"),
        ("f.csv", "Night\tHours\tAHI\tHumidifier\tCC+\tMode\tCA index\n2025-02-01\t6.5\t1.25\t3\t2.9\tAPAP\t0.125\n2025-02-02\t6.5\t1.25\t3,7\t\t  Mode é ✓ \"x\"  \t0.375\n"),
        ("g.csv", "Date,Usage seconds,AHI\n2025-03-01,25200,1\n2025-03-02,86400,1\n2025-03-03,86401,1\n2025-03-04,1,1\n"),
        ("h.csv", "Date,Usage (min),AHI\n2025-03-05,7h,1\n2025-03-06,444 min,1\n2025-03-07,24,1\n2025-03-08,6 hours,1\n2025-03-09,360 Minutes,1\n2025-03-10,7H24MIN,1\n2025-03-11,7:5,1\n2025-03-12,07:24:60,1\n"),
        ("i.csv", "Date,Usage,AHI\n2025-03-13,24,1\n2025-03-14,24.5,1\n2025-03-15,25,1\n2025-03-16,1440,1\n2025-03-17,1441,1\n2025-03-18,0.0000001,1\n2025-03-19,6 hrs,1\n2025-03-20,3600 s,1\n2025-03-21,\"7,5\",1\n2025-03-22,1 day,1\n"),
        ("j.csv", "SLEEP DATE , Usage_Hours , Apnea-Hypopnea Index , OA Index, CAI , HI , RERA index , Therapy mode\n2025-04-01, 7 , 2 , 1 , .5 , 0.25 , 0.1 , CPAP \n"),
        ("k.csv", "Datum,Date,Usage,Usage min,AHI,Total AHI,Durée d'utilisation (hh:mm)\nx,2025-04-02,,420,,3,\nx,2025-04-03,,,,4,06:30\nx,2025-04-04, ,420,1,,\n"),
        ("l.csv", "Date,Usage,AHI,Large leak pct\n2025-04-04,55 MİN,1,\n2025-04-05,6,1,100\n2025-04-06,6,1,100.5\n2025-04-07,6,1,\n2025-04-08,6,1,12.345\n"),
        ("m.csv", "Date,Usage (L/min),AHI,Pressure 95 (cm H2O),Leak (lpm),Leak_l_s,95th pressure\n2025-04-09,6,1,8,3,0.1,9\n"),
        ("n.csv", "Date,Usage,AHI\n2025-04-10,6,1.0005\n2025-04-11,6.0000005,1.0015\n2025-04-12,5.1234567,2.6745\n2025-04-13,7h 20m,1234567.891\n2025-04-14,6,12345678\n2025-04-15,6,1.\n2025-04-16,6,١\n٢٠٢٥-04-16,７h ３０m,２,５\n２025-04-16,6,x\n2025-٠4-16,6,1\n"),
        ("o.csv", "Date,Usage,AHI,OA,CA,HI,RERA,Snore,Flow limitation\n2025-04-17,5,1,0.5,0.1,0.3,0.7,2.5,0.9\n2025-04-18,2.5,1,0.2,0.6,1,1.4,0.12345,9999999\n"),
    ]
    yield "dates", [
        ("a.csv", f"{head}\n" + "".join(f"{d},6,{i}\n" for i, d in enumerate([
            "2026-01-05", "2026/01/06", "07/01/2026", "01/28/2026", "08-01-2026", "01-28-2026", "09.01.2026", "2026.01.10", "11/1/2026", "2026-1-12",
            "2026-01- 3", "13/01/26", "2026-02-30", "2024-02-29", "2100-02-29", "2000-02-29", "31/04/2026", "04/31/2026", "0000-01-01", "2026-01-15 22:00",
            " 2026-01-16 ", "\u00a02026-01-17\u2003", "2026-01/18", "+026-01-19", "1969-12-31", "1901-06-01", "2037-07-01", "2099-07-01", "2261-01-01", "2026-13-01",
            "2026-00-10", "2026-10-00", "2026-3-29", "25/10/2026", "2026-1-032", "20260120", "",
        ]))),
        ("far.csv", f"{head}\n2262-06-01,6,1\n2500-01-01,6,1\n9999-01-01,6,1\n1650-01-01,6,1\n0900-01-01,6,1\n"),
    ]
    yield "shape", [
        ("quotes.csv", f'"Date","Usage","AHI","Mode"\n"2025-05-01","6","1","a ""b"" c"\n2025-05-02,"6"x,1,"two\nlines"\n2025-05-03,6,1,ab"c"\n2025-05-04,x6,1,"d"\n'),
        ("blank.csv", f"\n\r\n  {head}\n\n\n2025-05-05,6\n2025-05-06,6,1\n\n\n2025-05-07,bad,1\n2025-05-08,6,1,extra\n\n"),
        ("crlf.csv", f"{head}\r\n2025-05-09,6,1\r\n\r\n2025-05-10,x,1\r\n2025-05-11,6,1"),
        ("open.csv", f'{head},Mode\n2025-05-12,6,1,"never closed\n2025-05-13,6,1,x\n'),
        ("double.csv", f"{head},AHI,Mode\n2025-05-14,6,1,2,m\n2025-05-15,6,1\n2025-05-16,6,1,,x\n"),
        ("twice.csv", f"{head}\n2025-05-17,6,1\n2025-05-18,6,1\n17/05/2025,7,2\n2025-05-17,bad,3\n"),
        ("empty_heading.csv", "Date,,Usage,AHI,\n2025-05-19,z,6,1,z\n"),
        ("mixed.csv", "Date;Usage;AHI,x\n2025-05-20;6;1,5\n"),
        ("tie.csv", "Date,Usage;AHI\n2025-05-21,6;1\n"),
        ("nothing.csv", ""), ("spaces.csv", " \r\n\ufeff "), ("header.csv", head), ("header2.csv", head + "\n\n"),
        ("latin.csv", "Jour;Durée;IAH\n2025-05-22;6;1\n".encode("latin-1")),
        ("latin2.csv", "Date;Usage;IAH;Mode;Source\n2025-05-23;6;1;Automatique décalé é;\xe9\xe8x\xff\n".encode("latin-1")),
        ("utf16.csv", f"{head}\n2025-05-24,6,1\n".encode("utf-16")),
        ("nul.csv", f"{head},Mode\n2025-05-25,6,1,a\0b\n"),
        ("full width.csv", "Ｄａｔｅ,Ｕsage,ＡＨＩ,½ x,Fuites Moy.\n2025-05-26,6,1,2,3\n"),
        ("REPORT.CSV", f"{head}\n2025-05-27,6,1\n"), ("é à.csv", f"{head}\n2025-05-28,6,1\n"),
        ("sample0.csv", f"nea_sample_data,{head}\ntrue,2025-05-29,6,1\n"), ("sample1.csv", f"{head},Nea Sample-Data\n2025-05-29,6,1,true\n"),
        ("table.txt", f"{head}\n2025-05-30,6,1\n"), ("table2.txt", "\n Nuit;Durée;IAH\n30.05.2025;6;1,5\n"), ("table3.txt", "Date,Usage\n2025-05-31 6h 1\n"),
        ("many.csv", f"{head}\n" + "".join(f"{date(2019, 1, 1) + timedelta(days=i)},6.{i},{i % 7}.5\n" for i in range(1200))),
    ]
    yield "refused csv", [
        ("oldmac.csv", f"{head}\r2025-06-01,6,1\r"), ("oldmac2.csv", f"{head}\n2025-06-02,6,1\r2025-06-03,6,1\n"),
        ("long.csv", f"{head},Mode\n2025-06-04,6,1," + "é" * 131073 + "\n"), ("fits.csv", f"{head},Mode\n2025-06-05,6,1," + "é" * 131072 + "\n"),
    ]
    marked = lambda at: "\n".join(",".join(x[:at] + [y] + x[at:]) for x, y in ((dashboard.split(","), "nea_sample_data"), (row.split(","), "true")))  # noqa: E731
    yield "again", [
        ("dashboard.csv", f"{dashboard}\r\n{row}\r\n"), ("dashboard.csv", f"{dashboard}\r\n{row}\r\n"), ("renamed.csv", f"{dashboard}\r\n{row}\r\n"),
        *((f"sample{k}.csv", marked(k)) for k in (0, 3, 15)),
        ("dashboard.csv", f"{head}\n2026-03-04,7,1.2\n"),
        ("counts.csv", "Date,Usage,AHI,OH count,CH count,CA count,H index\n2026-03-05,7,1.2,3,4,,9\n2026-03-06,7,1.2,3,,5,9\n2026-03-07,7,1.2,3.5,4,1,9\n"),
        ("counts.csv", "Date,Usage,AHI,OA count,CA count\n2026-03-05,7,1.2,3,4\n2026-03-08,3,1.2,3,4\n"),
        ("mixed.csv", "Date,Usage,AHI,OA,Pressure 95,Large Leak %,Pressure median\n2026-11-27,4,4.2,0.6,12,,10\n2026-11-28,8,7.3,1.5,18,98,15\n"),
        ("period.txt", "\n".join(PERIOD)), ("period.txt", "\n".join(PERIOD)), ("period copy.txt", "\n".join(PERIOD)), ("nights.txt", "\n".join(NIGHTS)),
        ("nights.txt", "\n".join(NIGHTS)), ("nights.csv", f"{head}\n2026-11-25,3,9\n"), ("nights.txt", "\n".join(NIGHTS)),
    ]


def texts():
    """Reports as plain text; the same lines are also printed as PDFs."""
    yield PERIOD
    yield FRENCH
    yield NIGHTS
    yield ["AHI: 0 /h"]
    yield ["Usage 6:30"]
    yield ["Average Usage: 5h 20m", "AHI (/h): 2.3", "Median Leak (L/s): 0.08", "Leak P95 (L/min): 10.1", "Median Pressure (cmH2O): 9.0"]
    yield ["Sample data - Synthetic recordings", "2026-11-25 7h 15m 4.5"]
    yield ["Nightly log -- Sample data", "2026-11-25 7h 15m 4.5"]
    yield ["Hello", "Nothing to read here"]
    yield ["Usage", "7h 10m", "Apnea-Hypopnea Index", "3.25", "Pressure", "P 95 12"]
    yield ["Period 27/11/2026 - 01/11/2026", "AHI 2"]
    yield ["Period 2026-02-30 to 2026-03-05", "AHI = 2,5"]
    yield ["Period 11/13/2026 to 12/14/2026", "AHI 2", "usage: 25h"]
    yield ["AHI 95th pressure 9", "Mean pressure 95 9", "Pressure 95% 11", "95 pressure 12"]
    yield ["AHI: 2.5events", "IAH: 3"]
    yield ["Median pressure 95", "AHI 12345678", "Total  AHI 1.2.3"]
    yield ["OAHI 3", "AHI index 4"]
    yield ["usage 12h", "leaks (l/s) 3 l/min", "95e percentile fuite 0,1 l / s"]
    yield ["2026-11-25 7h 4", "2026-11-25 6h 5", "2026-11-26 99:10 5", "x 2026-11-27 7h 5", "  2026-11-28   7 h 5   6", "2026-11-29 7h 5m6", "2026-11-30 7h 5."]
    yield ["2026-11-25 25h 4", "2026-11-26 0h 4"]
    yield ["29.02.2028 7:15 1,25 3,5 9,5 77", "12/31/2028 7:15 1", "31/12/2028 8:15 2"]


ODD_TEXT = [
    "2026-11-25 7h 4\u20282026-11-26 6h 5\x0c2026-11-27 5h 6\x852026-11-28 4h 7\x0b2026-11-29 4h 8\r2026-11-30 4h 9\x1c2026-12-01 1h 1",
    "\u00a02026-11-25\u20037h\u00a015\u202fm\u30004,5\n", "É2026-11-25 7h 4\n", "AHI\u00a0:\u00a02,5\n\n\nUsage\n:\n7:30\n", "ahı 3\naHI 4\n", "TOTAL AHİ 3\n", "2026-11-25 7h 5mın 4\n", "AHI 3\n" + "\n \r\n" * 3000 + "Usage 6h", "UſAGE 6:30\nLEAK 3\n",
    "DURÉE MOYENNE 6h\nduree moyenne 7h\n", "AHI 3|\nusage 7h|", "AHI 3/\n", "AHI (a) 3\nPressure ((x) 4\nLeak () = 5", "",
    "AHI 3\nPeriod 01/11/2026–05/11/2026", "AHI 3\nPeriod 01/11/2026 au 05/11/2026", "AHI 3\n1201/11/2026-05/11/2026-06/11/2026", "\n" * 3000 + "AHI 3", " " * 3000 + "AHI 3",
]


def random_csv(rng):
    names = {
        "date": ["Date", "Night", "Jour", "Nuit", "Session date", "sleep_date"], "usage": ["Usage", "Usage (min)", "Usage hours", "Durée", "Observance", "Duration (minutes)", "Temps", "Usage seconds"],
        "ahi": ["AHI", "IAH", "IAH/h", "AHI (events/h)", "Total AHI"],
    }
    more = [
        "OA", "OAI", "CA index", "Hypopnées", "HI", "RERA", "Snore", "Ronflement", "FL runs", "Pressure", "Pression moy (cmH2O)", "Pressure 95", "P95 pressure", "Max pressure",
        "Fuites moy (L/s)", "Leak (L/min)", "Leak 95", "Fuites 95 (l/s)", "Large leak (%)", "Fuites importantes", "Mode", "Humidifier", "CC+", "OA count", "CA count", "OH count", "CH count",
        "Source", "Sessions", "AHI no CH", "Notes",
    ]
    chosen = [rng.choice(names[k]) for k in names] + rng.sample(more, rng.randrange(len(more)))
    rng.shuffle(chosen)
    mark = rng.choice([";", ",", "\t"])

    def number(top):
        s = f"{rng.random() * top:.{rng.randrange(5)}f}"
        return s.replace(".", ",") if rng.random() < 0.3 else s

    def cell(name):
        if rng.random() < 0.06:
            return rng.choice(["", " ", "-", "n/a", "1..2", "-1", "1e3"])
        if name in names["date"]:
            d = date(2026, 1, 1) + timedelta(days=rng.randrange(400))
            return d.strftime(rng.choice(["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"]))
        if name in names["usage"]:
            h, m, s = rng.randrange(12), rng.randrange(62), rng.randrange(60)
            return rng.choice([f"{h}h {m}m", f"{h:02}:{m:02}", f"{h}:{m:02}:{s:02}", number(12), number(600), f"{h} h", f"{m} min", f"{h}h{m:02}"])
        if name in ("Mode", "Source", "Notes"):
            return rng.choice(["APAP", "CPAP fixe", "é;,\"", "SD card", "x\ny"])
        if "count" in name or name == "Sessions":
            return str(rng.randrange(60))
        return number(120 if "arge" in name else 20) + rng.choice(["", "", "", " %", "/h", " cmH2O", " L/s", " L/min", " events/h"])

    lines = [chosen] + [[cell(n) for n in chosen] for _ in range(rng.randrange(1, 9))]
    for line in lines[1:]:
        if rng.random() < 0.1:
            line.pop()
        elif rng.random() < 0.05:
            line.append("more")
    quoted = [[f'"{x.replace(chr(34), chr(34) * 2)}"' if any(c in x for c in mark + '"\n') or rng.random() < 0.1 else x for x in line] for line in lines]
    return rng.choice(["\n", "\r\n"]).join(mark.join(line) for line in quoted) + rng.choice(["", "\n", "\n\n"])


# PDF ----------------------------------------------------------------------------------------------

def printed(lines, font="Helvetica", size=12, **options):
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4, **options)
    c.setFont(font, size)
    for i, line in enumerate(lines):
        c.drawString(72, 750 - 20 * i, line)
    c.save()
    return out.getvalue()


def drawn(draw, **options):
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4, **options)
    draw(c)
    c.save()
    return out.getvalue()


def written(content, fonts, extra=(), resources="", pages=1):
    """A PDF put together by hand: `fonts` are the /Font entries, `extra` further objects from number 10 on."""
    streams = content if isinstance(content, list) else [content]
    kids = " ".join(f"{30 + i} 0 R" for i in range(pages))
    objects = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: f"<< /Type /Pages /Kids [{kids}] /Count {pages} /Resources << /Font << {fonts} >> {resources} >> >>".encode()}
    refs = " ".join(f"{20 + i} 0 R" for i in range(len(streams)))
    for i in range(pages):
        objects[30 + i] = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {refs if len(streams) == 1 else f'[{refs}]'} >>".encode()
    for i, s in enumerate(streams):
        s = s if isinstance(s, tuple) else (s, "")
        objects[20 + i] = f"<< /Length {len(s[0])} {s[1]} >>\nstream\n".encode() + s[0] + b"\nendstream"
    for i, e in enumerate(extra):
        objects[10 + i] = e if isinstance(e, bytes) else e.encode()
    out, places = bytearray(b"%PDF-1.5\n"), {}
    for n, body in sorted(objects.items()):
        places[n] = len(out)
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {max(objects) + 1}\n0000000000 65535 f \n".encode()
    for n in range(1, max(objects) + 1):
        out += b"%010d 00000 n \n" % places[n] if n in places else b"0000000000 65535 f \n"
    return bytes(out + f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())


def stream(data, extra=""):
    data = data if isinstance(data, bytes) else data.encode()
    return f"<< /Length {len(data)} {extra} >>\nstream\n".encode() + data + b"\nendstream"


def wide_pdf(lines, cmap, code, widths="/W [3 [250] 4 200 500]", encoding="/Identity-H", move="0 -20 Td"):
    """Two-byte codes with a /ToUnicode map, as Word, Chrome and most report writers make them."""
    body = b"BT /F1 12 Tf 72 750 Td " + b" ".join(b"<" + "".join(f"{code(c):04X}" for c in line).encode() + f"> Tj {move}".encode() for line in lines) + b" ET"
    return written(
        (zlib.compress(body), "/Filter /FlateDecode"), "/F1 10 0 R",
        [
            f"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Made /Encoding {encoding} /DescendantFonts [11 0 R] /ToUnicode 12 0 R >>",
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /ABCDEF+Made /DW 1000 {widths} /FontDescriptor 13 0 R >>",
            stream(zlib.compress(cmap(sorted({c for line in lines for c in line})).encode()), "/Filter /FlateDecode"),
            "<< /Type /FontDescriptor /FontName /ABCDEF+Made /Flags 4 /FontBBox [0 0 1000 1000] /ItalicAngle 0 /Ascent 800 /Descent -200 >>",
        ],
    )


def pdf_files():
    pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))
    for i, lines in enumerate(texts()):
        yield f"text {i}", printed(lines, "Vera" if any(ord(c) > 255 for x in lines for c in x) else "Helvetica")
    for font in ("Times-Roman", "Times-BoldItalic", "Helvetica-Bold", "Courier", "Courier-BoldOblique", "Vera"):
        for lines in (PERIOD, FRENCH[:5], NIGHTS):
            yield f"{font} {lines[0]}", printed(lines, font, 9)
    yield "plain stream", printed(PERIOD, pageCompression=0)
    yield "packed", printed(PERIOD, pageCompression=1)

    def cells(c):
        for y, line in enumerate(NIGHTS[1:]):
            for x, word in enumerate(line.split()):
                c.drawString(60 + 90 * x, 700 - 18 * y, word)
    yield "cells", drawn(cells)

    def columns(c):
        for x in range(5):
            for y in range(4):
                c.drawString(60 + 90 * x, 700 - 18 * y, [f"2026-11-0{y + 1}", "7h 15m", "4.5", "0.7", "12.1"][x])
    yield "columns first", drawn(columns)

    def close(c):
        for y, gap in enumerate((0, 1, 2, 3, 4, 6)):
            x = 60
            for word in ("2026-11-2" + str(y), "7h", "15m", "4.5"):
                c.drawString(x, 700 - 18 * y, word)
                x += c.stringWidth(word, "Helvetica", 12) + gap
    yield "close words", drawn(close)

    def text_object(c):
        t = c.beginText(72, 700)
        t.setFont("Times-Roman", 11)
        t.setCharSpace(1.5)
        t.textLine("Average Usage: 6h 54m")
        t.setWordSpace(8)
        t.setHorizScale(70)
        t.textLine("Total AHI: 2.9 /h")
        t.setLeading(4)
        t.textLine("95th Pressure: 10.2")
        t.textOut("Median Leak: ")
        t.setFont("Helvetica-Bold", 15)
        t.setRise(3)
        t.textOut("4.8 L/min")
        t.moveCursor(0, 30)
        t.textLine("Period: 2026-11-01 to 2026-11-27")
        c.drawText(t)
    yield "text object", drawn(text_object)

    def turned(c):
        for angle, line in zip((90, 180, 270, 45, 0), ("AHI 2.9", "Usage 6h 54m", "Leak 3", "Pressure 9", "95 pressure 11")):
            c.saveState()
            c.translate(300, 400)
            c.rotate(angle)
            c.drawString(20, 0, line)
            c.drawString(20, -20, "next line")
            c.restoreState()
    yield "turned", drawn(turned)

    def form(c):
        c.beginForm("inner")
        c.drawString(72, 650, "Total AHI: 2.9 /h")
        c.endForm()
        c.beginForm("outer")
        c.drawString(72, 700, "Average Usage: 6h 54m")
        c.doForm("inner")
        c.endForm()
        c.drawString(72, 750, "Report")
        c.doForm("outer")
        c.scale(2, 2)
        c.drawString(36, 300, "Median Leak: 4.8")
        c.doForm("inner")
        c.showPage()
        c.drawString(72, 750, "Second page")
        c.doForm("outer")
    yield "forms", drawn(form)

    def pages(c):
        for i in range(40):
            c.drawString(72, 750, "Night log")
            for y in range(30):
                c.drawString(72, 700 - 15 * y, f"{date(2022, 1, 1) + timedelta(days=30 * i + y)} 6h {y}m {y / 7:.1f} 1 9")
            c.showPage()
    yield "forty pages", drawn(pages)
    out, styles = io.BytesIO(), getSampleStyleSheet()
    SimpleDocTemplate(out).build([
        Paragraph("<b>AHI</b>: 2.9 and a longer paragraph that is justified over several lines. " * 6, styles["BodyText"]), Paragraph("Average <i>Usage</i>: 6h <super>5</super>4m", styles["BodyText"]),
        Table([x.split() for x in NIGHTS[1:]]), Table([["Pressure", "9.1"], ["95th Pressure", "11.2"], ["Leak\n95th", "8.6"]]),
    ])
    yield "paragraphs", out.getvalue()
    yield "blank page", drawn(lambda c: c.showPage())
    yield "only a box", drawn(lambda c: c.rect(10, 10, 100, 100))

    # Two-byte fonts, with the maps written in every allowed shape.
    head = "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n/CMapName /Made def\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
    code = lambda c: (ord(c) * 7 + 5) % 65521  # noqa: E731
    u = lambda c: c.encode("utf-16-be").hex()  # noqa: E731
    shapes = {
        "pairs": lambda cs: head + f"{len(cs)} beginbfchar\n" + "\n".join(f"<{code(c):04X}> <{u(c)}>" for c in cs) + "\nendbfchar\nendcmap",
        "one line": lambda cs: head.replace("\n", " ") + f"{len(cs)} beginbfchar " + " ".join(f"<{code(c):04x}><{u(c)}>" for c in cs) + " endbfchar endcmap",
        "old mac lines": lambda cs: (head + "9 beginbfchar\n" + "\n".join(f"<{code(c):04X}> <{u(c)}>" for c in cs) + "\nendbfchar").replace("\n", "\r"),
        "ranges": lambda cs: head + "9 beginbfrange\n" + "\n".join(f"<{code(c):04X}> <{code(c):04X}> <{u(c)}>" for c in cs) + "\nendbfrange",
        "lists": lambda cs: head + "9 beginbfrange\n" + "\n".join(f"<{code(c):04X}> <{code(c):04X}>[<{u(c)}>]" for c in cs) + "\nendbfrange",
        "comments": lambda cs: head + "% note\n9 beginbfchar\n%<0001> <0041>\n" + "\n".join(f"< {code(c):04X} >\t<{u(c)[:2]} {u(c)[2:]}>" for c in cs) + "\nendbfchar",
        "broken lines": lambda cs: head + "9 beginbfchar\n<00> <zz>\n<123> <0041>\n<0001> <00411>\n" + "\n".join(f"<{code(c):04X}> <{u(c)}>" for c in cs) + "\n<0004> <>\nendbfchar\n3 beginbfrange\n<0001>\n<0002> <0003>\n<0001> <0002> <41>\nendbfrange",
        "none": lambda cs: head,
    }
    for name, shape in shapes.items():
        for lines in (PERIOD, FRENCH, NIGHTS):
            yield f"wide {name} {lines[0]}", wide_pdf(lines, shape, code)
    straight = "9 beginbfrange\n<0020> <007E> <0020>\n<00A0> <00FF> <00A0>\nendbfrange"
    yield "wide straight", wide_pdf(PERIOD, lambda cs: straight, ord)
    yield "wide long list", wide_pdf(PERIOD, lambda cs: "1 beginbfrange\n<0020> <007E> [\n" + "\n".join(" ".join(f"<{i:04X}>" for i in range(a, min(a + 9, 127))) for a in range(32, 127, 9)) + "\n]\nendbfrange", ord)
    yield "wide ligature", wide_pdf(["AHI 2.9", "ﬂ 3"], lambda cs: straight + "\n1 beginbfchar\n<FB02> <0066006C>\nendbfchar\n1 beginbfrange\n<0100> <0102> <00660041>\nendbfrange", ord)
    yield "wide beyond", wide_pdf(["AHI 2.9 𝟗", "Usage 6h"], lambda cs: straight, lambda c: min(ord(c), 0xD835))
    for widths in ("", "/W [32 126 500]", "/W [32 [250 300] 40 50 600 60 70]", "/DW 300", "/W [32 [0]]", "/W [0 [1000]]"):
        yield f"wide widths {widths}", wide_pdf(PERIOD, lambda cs: straight, ord, widths)
    yield "wide right moves", wide_pdf(["Usage", "6h", "54m", "AHI 3"], lambda cs: straight, ord, "/W [32 126 500]", move="40 0 Td")
    yield "wide utf16", wide_pdf(PERIOD, lambda cs: "", ord, encoding="/UniGB-UTF16-H")
    yield "wide ucs2", wide_pdf(PERIOD, lambda cs: "", ord, encoding="/UniGB-UCS2-H")
    yield "wide unknown", wide_pdf(PERIOD, lambda cs: straight, ord, encoding="/Whatever")

    # One-byte fonts and the drawing instructions other programs use.
    plain = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    simple = lambda body, font=plain, *more, **kw: written(body if isinstance(body, (bytes, list)) else body.encode("latin-1"), "/F1 10 0 R", [font, *more], **kw)  # noqa: E731
    lines = " ".join(f"({x.replace('(', chr(92) + '(').replace(')', chr(92) + ')')}) Tj 0 -20 Td" for x in PERIOD)
    page = f"BT /F1 12 Tf 72 750 Td {lines} ET"
    for name, font in {
        "bare": "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", "mac": plain.replace("WinAnsi", "MacRoman"), "arial": plain.replace("Helvetica", "Arial"),
        "times": plain.replace("Helvetica", "TimesNewRoman,BoldItalic"), "stranger": plain.replace("Helvetica", "Stranger"), "unknown code": plain.replace("WinAnsi", "Odd"),
        "symbol": "<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>", "dingbats": "<< /Type /Font /Subtype /Type1 /BaseFont /ZapfDingbats >>",
        "widths": "<< /Type /Font /Subtype /TrueType /BaseFont /Made /FirstChar 32 /Widths [" + " ".join(str(200 + 3 * i) for i in range(95)) + "] /Encoding /WinAnsiEncoding >>",
        "fixed": "<< /Type /Font /Subtype /TrueType /BaseFont /Made /FirstChar 65 /Widths [600.7 600 600] /FontDescriptor << /Type /FontDescriptor /Flags 33 /MissingWidth 610 >> >>",
        "shifted": "<< /Type /Font /Subtype /Type1 /BaseFont /Made /Encoding << /Differences [48 /one /two /three /zero 65 /uni0042 /u0043 /AE /Aacute /g77 /afii10017 /a1 /space] >> >>",
        "shifted base": "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /BaseEncoding /MacRomanEncoding /Differences [48 /one 1.5 /two 32 /A] >> >>",
        "empty encoding": "<< /Type /Font /Subtype /TrueType /BaseFont /Helvetica /Encoding << /Type /Encoding >> >>",
        "drawn letters": "<< /Type /Font /Subtype /Type3 /FontMatrix [0.01 0 0 0.01 0 0] /FontBBox [0 0 10 10] /FirstChar 32 /Widths [30 40 50 60] /CharProcs << /A 9 0 R /B 9 0 R >> /Encoding << /Differences [65 /A] >> >>",
        "drawn shapes": "<< /Type /Font /Subtype /Type3 /FontMatrix [0.01 0 0 0.01 0 0] /FirstChar 32 /Widths [30 40 50 60] /CharProcs << /shape1 9 0 R >> /Encoding << /Differences [65 /shape1] >> >>",
    }.items():
        yield f"font {name}", simple(page, font)
    named = "3 beginbfchar\n<41> <0061>\n<48> <0048>\n<49> <0049>\nendbfchar\n1 beginbfrange\n<30> <39> <0030>\nendbfrange"
    yield "font one-byte map", simple(page, plain.replace(" >>", " /ToUnicode 11 0 R >>"), stream(named))
    yield "font two-byte map", simple(page, plain.replace(" >>", " /ToUnicode 11 0 R >>"), stream(named.replace("<4", "<004").replace("<3", "<003")))
    yield "font named map", simple(page, plain.replace(" >>", " /ToUnicode /Identity-H >>"))
    program = "%!PS-AdobeFont-1.0\n/Encoding 256 array\n0 1 255 {1 index exch /.notdef put} for\ndup 65 /H put\ndup 72/A put\ndup 300 /B put\ndup 66 /nothing put\nreadonly def\neexec\nxx"
    own = "<< /Type /Font /Subtype /Type1 /BaseFont /Made /FontDescriptor << /Type /FontDescriptor /Flags 32 /FontFile 11 0 R >>"
    yield "font own codes", simple(page, own + " >>", stream(program))
    yield "font own codes changed", simple(page, own + " /Encoding << /Differences [73 /J] >> >>", stream(program))
    for name, body in {
        "kerned": "BT /F1 12 Tf 72 700 Td [(A)20(H)-30(I)-250(2)-10(.)5(9)] TJ T* [(Us)-120(age)-133(6h)-134( )-300(5)-600(4m)] TJ ET",
        "quotes": "BT /F1 12 Tf 14 TL 72 700 Td (Average Usage: 6h) Tj (AHI 2.9) ' 3 1 (Pressure 9 a b) \" T* (Leak 3) Tj ET",
        "leading": "BT /F1 12 Tf 72 700 TD (AHI 2.9) Tj 0 -14 TD (Usage 6h) Tj T* (Leak 3) Tj 0 (x) TD (Pressure 9) Tj ET",
        "placed": "BT /F1 1 Tf 12 0 0 12 72 700 Tm (AHI) Tj 12 0 0 12 100 700 Tm (2.9) Tj 12 0 0 12 72 688 Tm (Usage) Tj 12 0 0 12 104 690 Tm (6h) Tj 1 2 3 Tm (Leak 3) Tj ET",
        "raised": "BT /F1 12 Tf 72 700 Td (Usage 6) Tj /F1 6 Tf 0 5 Td (h) Tj 0 -5 Td /F1 12 Tf ( 54m) Tj 0 -9 Td (AHI 3) Tj 0 -10 Td (AHI 4) Tj ET",
        "scaled": "q 0.1 0 0 0.1 0 0 cm BT /F1 120 Tf 720 7000 Td (AHI 2.9) Tj ET q 2 0 0 2 0 0 cm BT /F1 60 Tf 360 3300 Td (Usage) Tj 200 0 Td (6h) Tj ET Q Q Q BT /F1 12 Tf 72 500 Td (Leak 3) Tj ET 1 0 cm BT 9 9 Td (x) Tj ET",
        "separate blocks": "BT /F1 12 Tf 72 700 Td (AHI) Tj ET BT /F1 12 Tf 110 700 Td (2.9) Tj T* ET BT 140 700 Td (/h) Tj ET BT 72 650 Td (Usage 6h) Tj ET",
        "escapes": r"BT /F1 12 Tf 72 700 Td (A\110I \(x\) \062\0569 \d\400 \53\
2 \\) Tj <20 41 4> Tj <> Tj (nested (paren) ok) Tj T* 14 TL T* (Dur\351e moyenne 6h) Tj ET",
        "no font": "BT 72 700 Td (AHI 2.9) Tj 0 -20 Td /F9 12 Tf (Usage 6h) Tj 0 -20 Td /F1 Tf (Leak 3) Tj ET",
        "odd numbers": "BT /F1 +12. Tf 72. 700 Td (AHI 2.9) Tj -.0 -20.50 Td (Usage 6h) Tj 50 Tz .5 Tc 60 0 Td (Leak 3) Tj ET",
        "comments": "% first\nBT /F1 12 Tf % size\n72 700 Td (AHI 2.9 % not one) Tj ET",
        "marked": "/Span << /MCID 0 /ActualText (x>>y) /L [1 2 << /A true >>] >> BDC BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj ET EMC /P <</MCID 1>>BDC BT/F1 12 Tf 72 680 Td(Usage 6h)Tj ET EMC",
        "picture": "BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj ET q 10 0 0 10 0 0 cm BI /W 2 /H 2 /BPC 8 /CS /G ID ab(d EI Q BT /F1 12 Tf 72 680 Td (Usage 6h) Tj ET",
        "right to left": "BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj ET",
        "empty text": "BT /F1 12 Tf 72 700 Td () Tj 100 0 Td (AHI) Tj Tj 3 Tj [] TJ 60 0 Td (2.9) Tj ET",
        "nothing": "", "no text": "0 0 10 10 re f",
    }.items():
        yield f"page {name}", simple(body)
    hebrew = "4 beginbfchar\n<41> <05D0>\n<42> <05D1>\n<43> <0661>\n<44> <0627>\nendbfchar"
    yield "page hebrew", simple("BT /F1 12 Tf 72 700 Td (AB 12 C-xAB) Tj (BA) Tj 0 -20 Td (AHI 3 AB) Tj 0 -20 Td (IIH 2.9) Tj ET", plain.replace(" >>", " /ToUnicode 11 0 R >>"), stream(hebrew))
    body = page.encode()
    import base64

    packed = {
        "a85": (base64.a85encode(body) + b"~>", "/Filter /ASCII85Decode"), "a85 flate": (base64.a85encode(zlib.compress(body)) + b"~>", "/Filter [/ASCII85Decode /FlateDecode]"),
        "hex": (body.hex().encode() + b">", "/Filter /ASCIIHexDecode"), "lzw": (LzwCodec().encode(body), "/Filter /LZWDecode"), "long lzw": (LzwCodec().encode(body * 40), "/Filter [/LZWDecode]"),
        "runs": (b"".join(bytes([len(body[i:i + 128]) - 1]) + body[i:i + 128] for i in range(0, len(body), 128)) + b"\xfe \x80", "/Filter /RunLengthDecode"),
        "predictor": (zlib.compress(b"".join(b"\0" + body.ljust(-(-len(body) // 20) * 20)[i:i + 20] for i in range(0, len(body), 20))), "/Filter /FlateDecode /DecodeParms << /Predictor 12 /Columns 20 >>"),
    }
    for name, one in packed.items():
        yield f"packed {name}", simple([one])
    yield "split content", simple([b"BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj", b"0 -20 Td (Usage 6h) Tj ET\n", b"", b"BT 72 600 Td (Leak 3) Tj ET"], pages=3)
    looped = stream("BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj ET /X1 Do", "/Type /XObject /Subtype /Form /Resources << /Font << /F1 10 0 R >> /XObject << /X1 11 0 R >> >>")
    yield "form in itself", simple("BT /F1 12 Tf 72 750 Td (Usage 6h) Tj ET /X1 Do /X2 Do /X9 Do", plain, looped, stream("x", "/Subtype /Image"), resources="/XObject << /X1 11 0 R /X2 12 0 R >>")
    yield "form without fonts", simple("/X1 Do BT /F1 12 Tf 72 750 Td (Usage 6h) Tj ET", plain, stream("BT (AHI 3) Tj ET", "/Subtype /Form"), resources="/XObject << /X1 11 0 R >>")

    # The same report saved again by another program: compressed object lists, a later change.
    for name, source in (("simple", printed(PERIOD)), ("wide", wide_pdf(FRENCH, shapes["pairs"], code)), ("embedded", printed(FRENCH, "Vera"))):
        writer, out = PdfWriter(clone_from=PdfReader(io.BytesIO(source))), io.BytesIO()
        writer.compress_identical_objects()
        writer.write(out)
        yield f"saved again {name}", out.getvalue()
        writer, out = PdfWriter(io.BytesIO(source), incremental=True), io.BytesIO()
        writer.add_metadata({"/Title": "Changed"})
        writer.write(out)
        yield f"changed later {name}", out.getvalue()


def listed(source):
    """The same PDF with its objects packed in a compressed list and an index stream, as Word and many others save it."""
    reader = PdfReader(io.BytesIO(source))
    plain, streams = {}, {}
    for n in range(1, reader.trailer["/Size"]):
        found = re.search(rb"(?<!\d)%d 0 obj\s*(.*?)\s*endobj" % n, source, re.S)
        if found:
            (streams if b"stream" in found[1] else plain)[n] = found[1]
    count = reader.trailer["/Size"]
    body, places = b"", []
    for n, x in plain.items():
        places.append(f"{n} {len(body)}")
        body += x + b"\n"
    first = (" ".join(places) + " ").encode()
    streams[count] = stream(zlib.compress(first + body), f"/Type /ObjStm /N {len(plain)} /First {len(first)} /Filter /FlateDecode")
    out, rows = bytearray(b"%PDF-1.5\n"), {0: (0, 0, 0)} | {n: (2, count, i) for i, n in enumerate(plain)}
    for n, x in streams.items():
        rows[n] = (1, len(out), 0)
        out += b"%d 0 obj\n" % n + x + b"\nendobj\n"
    start = rows[count + 1] = (1, len(out), 0)
    table = b"".join(a.to_bytes(1, "big") + b.to_bytes(3, "big") + c.to_bytes(1, "big") for a, b, c in (rows.get(n, (0, 0, 0)) for n in range(count + 2)))
    root = reader.trailer.raw_get("/Root").idnum
    index = stream(zlib.compress(table), f"/Type /XRef /Size {count + 2} /W [1 3 1] /Root {root} 0 R /Filter /FlateDecode")
    return bytes(out + b"%d 0 obj\n" % (count + 1) + index + b"\nendobj\nstartxref\n%d\n%%%%EOF\n" % start[1])


def damaged(b):
    """The faults of PDFs that went through a careless program; pypdf repairs most of them."""
    start = int(re.findall(rb"startxref\s+(\d+)", b)[-1])
    said = lambda n: b.replace(b"startxref\n%d" % start, b"startxref\n%d" % n)  # noqa: E731
    moved = lambda by: re.sub(rb"(\d{10}) 00000 n", lambda m: b"%010d 00000 n" % (int(m[1]) * (by > 0) + by), b)  # noqa: E731
    longer = lambda by: re.sub(rb"/Length (\d+)", lambda m: b"/Length %d" % (int(m[1]) + by), b, count=1)  # noqa: E731
    yield "lines in front", b"HTTP/1.1 200 OK\r\n\r\n" + b
    yield "line break in front", b"\r\n" + b
    yield "mark in front", b"\xef\xbb\xbf" + b
    for n in (start - 3, start + 3, 0, 99999999):
        yield f"index said at {n}", said(n)
    yield "index not said", b[: b.index(b"startxref")] + b"%%EOF\n"
    for by in (1, 40, 0):
        yield f"objects moved {by}", moved(by)
    yield "short index lines", re.sub(rb"( [nf]) \n", rb"\1\n", b)
    yield "index from one", b.replace(b"xref\n0 ", b"xref\n1 ")
    yield "no trailer", b.replace(b"trailer", b"tralier")
    yield "length too short", longer(-2)
    yield "length too long", longer(2)
    yield "no lengths", re.sub(rb"/Length (\d+)", lambda m: b"/Length 0".ljust(len(m[0])), b)
    yield "no end mark", b.replace(b"%%EOF", b"")
    yield "zeros after", b + b"\0" * 900
    yield "page after", b + b"<html>\n" * 900
    yield "windows line ends", b.replace(b"endstream\n", b"endstream\r\n")
    yield "no line end before endstream", b.replace(b"\nendstream", b"endstream")
    yield "old mac stream", b.replace(b"stream\n", b"stream\r")
    if b"trailer" in b:  # In an index stream the count also cuts off pypdf's own list; Blood still finds every object.
        yield "count too small", re.sub(rb"/Size \d+", b"/Size 3", b)


def locked(source, method, password="", **more):
    writer, out = PdfWriter(clone_from=PdfReader(io.BytesIO(source))), io.BytesIO()
    writer.encrypt(password, "owner (\\)", algorithm=method, **more)
    writer.write(out)
    return out.getvalue()


def mended_pdfs():
    """Damaged and restricted files. Where Python reads one, Blood must read the same; else both refuse."""
    straight = lambda cs: "9 beginbfrange\n<0020> <00FF> <0020>\nendbfrange"  # noqa: E731
    sources = {"simple": printed(PERIOD), "wide": wide_pdf(FRENCH, straight, ord), "nights": printed(NIGHTS, pageCompression=0)}
    # Some table headings have an /ID too, which is not the file's.
    sources["headings"] = written(b"BT /F1 12 Tf 72 700 Td (AHI 2.9) Tj ET", "/F1 10 0 R", ["<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ID (th1) >>"])
    sources |= {f"listed {k}": listed(v) for k, v in sources.items()}
    for kind, source in sources.items():
        yield f"{kind} whole", source
        for name, data in damaged(source):
            yield f"{kind} {name}", data
        for method in ("RC4-40", "RC4-128"):
            yield f"{kind} restricted {method}", locked(source, method)
            yield f"{kind} restricted {method} moved", b"\n" + locked(source, method)
        yield f"{kind} password", locked(source, "RC4-128", "secret")


def broken_pdfs():
    """Files neither version can read. Blood says so in its own words, except for an empty file."""
    good = printed(PERIOD)
    yield "empty", b"", "Cannot read an empty file"
    yield "not a pdf", b"Date,Usage,AHI\n2026-01-01,6,1\n" * 3, "This PDF could not be read"
    yield "half", good[: len(good) // 2], "This PDF could not be read"
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(good)))
    writer.encrypt("secret", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    yield "locked", out.getvalue(), "This PDF is locked"


# Comparing ----------------------------------------------------------------------------------------

def check(tmp, nea, same, compare_databases):
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)  # It comments on every damaged file.

    def blood(*args):
        return subprocess.run([str(nea), *map(str, args)], capture_output=True, text=True, timeout=60)

    def python_says(path, db, raw):
        try:
            r = access_lite_importer.import_access_lite_report(path, db_path=db, raw_dir=raw)
        except Exception as e:
            return f"refused: {e}"
        return "\n".join([f"{r.rows_imported} added, {r.rows_updated} updated, {r.rows_skipped} skipped", *(f"  {w}" for w in r.warnings)])

    def blood_says(path, db, raw):
        done = blood("import", path, "--db", db, "--raw-dir", raw)
        return f"refused: {done.stderr.strip()}" if done.returncode else done.stdout.rstrip("\n")

    def run(name, files, start=None):
        """Both versions take the files in turn; their answers, databases and kept copies are compared."""
        home = tmp / name.replace(" ", "_")
        home.mkdir()
        if start:
            for k in ("py", "bl"):
                shutil.copy(start, home / f"{k}.sqlite")
        paths = []
        for i, (file, data) in enumerate(files):
            (home / str(i)).mkdir()
            paths.append(home / str(i) / file)
            paths[-1].write_bytes(data if isinstance(data, bytes) else data.encode())
        with ThreadPoolExecutor(1) as other:
            theirs = other.submit(lambda: [blood_says(p, home / "bl.sqlite", home / "blraw") for p in paths])
            ours = [python_says(p, home / "py.sqlite", home / "pyraw") for p in paths]
            for path, a, b in zip(paths, ours, theirs.result()):
                same(a, b, f"{name}: {path.name}")
        compare_databases(home / "py.sqlite", home / "bl.sqlite", f"Reports, {name} ({len(files)} files)")
        kept = [{p.name: p.read_bytes().hex() for p in (home / d / "reports").glob("*")} for d in ("pyraw", "blraw")]
        same(kept[0], kept[1], f"{name}: kept copies")

    for name, files in csv_files():
        run(name, files)
    written_out = ["\n".join(x) for x in texts()] + ODD_TEXT
    run("text", [(f"{i}.txt", t) for i, t in enumerate(written_out)])
    rng = random.Random(7)
    run("random csv", [(f"{i}.csv", random_csv(rng)) for i in range(150)])

    # Reports next to nights a card and a Bluetooth sync already filled, and the averages an old version kept as a night.
    start = tmp / "start.sqlite"
    fixture_generator.generate_synthetic_nea_card(tmp / "card", nights=2, duration_scale=0.05)
    nights = sefam_parser.import_sefam_directory(tmp / "card", start, tmp / "startraw").sleep_dates
    ble = [{"raw_hex": raw.hex(), "start_ptr": f"0x{a:08x}", "end_ptr": f"0x{b:08x}"} for a, b, raw in fixture_generator.make_synthetic_ble_sessions(2, 60)]
    (tmp / "ble.json").write_text(json.dumps({"device": {"ble_name": "1265R00000001BLE", "serial": "1265R00000001"}, "sessions": ble}))
    nights += sefam_ble.import_ble_dump(tmp / "ble.json", db_path=start, raw_dir=tmp / "startraw").sleep_dates
    old = access_lite_importer.get_connection(start)
    old.execute("INSERT INTO devices (serial) VALUES ('1265R-ACCESS-LITE')")
    old.execute(
        """INSERT INTO sessions (device_id, session_key, source_type, sleep_date, start_time_ms, end_time_ms, usage_seconds, ahi, content_checksum, raw_metadata_json)
           SELECT id, 'access_lite:2026-11-27', 'access_lite', '2026-11-27', 0, 0, 25200, 2.9, 'prior-report', ? FROM devices WHERE serial = '1265R-ACCESS-LITE'""",
        (json.dumps({"notes": "Period summary imported from Sefam Access Lite report"}),),
    )
    old.execute("INSERT INTO period_summaries (checksum, ahi, legacy_session_id) SELECT content_checksum, ahi, id FROM sessions WHERE content_checksum = 'prior-report'")
    old.commit()
    old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    old.close()
    over = "Date,Usage,AHI\n" + "".join(f"{d},7,25\n" for d in sorted(set(nights))) + "2026-11-27,6.1,1.4\n2027-06-01,5,1.5\n"
    run("beside other sources", [("a.csv", over), ("a.csv", over), ("b.csv", over.replace(",25", ",24"))], start)

    def read_by_python(path):
        try:
            # Half a character pair can't be stored as UTF-8; Blood writes a replacement mark for it.
            return "\n".join(page.extract_text() for page in PdfReader(path).pages).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        except Exception:
            return None

    def read_by_blood(path):
        done = subprocess.run([str(nea), "report-text", str(path)], capture_output=True, timeout=60)
        return None if done.returncode else done.stdout[:-1].decode()

    for group, pdfs in ("pdf", list(pdf_files())), ("mended pdf", list(mended_pdfs())):
        folder = tmp / f"{group} text"
        folder.mkdir()
        paths = [folder / f"{i} {name.replace('/', '_')}.pdf" for i, (name, _) in enumerate(pdfs)]
        for path, (_, data) in zip(paths, pdfs):
            path.write_bytes(data)
        if group == "pdf":
            run(group, [(path.name, data) for path, (_, data) in zip(paths, pdfs)])
        with ThreadPoolExecutor(4) as pool:
            theirs = pool.map(read_by_blood, paths)
            ours = [read_by_python(p) for p in paths]
            for path, x, y in zip(paths, ours, theirs):
                same(x, y, f"text of {path.name}")
        print(f"Reports, text of {len(paths)} {group} files, letter by letter: {sum(x is not None for x in ours)} read, {sum(x is None for x in ours)} refused by Python")
    for name, data, words in broken_pdfs():
        path = tmp / f"{name}.pdf"
        path.write_bytes(data)
        a, b = python_says(path, tmp / "broken.sqlite", tmp / "raw"), blood_says(path, tmp / "broken_bl.sqlite", tmp / "raw")
        same(True, a.startswith("refused") and b.startswith(f"refused: {words}"), f"refusal of {name} PDF (Python: {a!r}, Blood: {b!r})")
