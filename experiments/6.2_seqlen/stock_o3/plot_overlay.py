"""Render the verified series in the same vector style as thesis Figure 6.1b."""
import math
from pathlib import Path
import sys


def plot(root, rows, variant):
    # The container has an offline copy of the helper and fonts used by Figure 6.1.
    sys.path.insert(0, "/inputs" if Path("/inputs/figstyle.py").is_file()
                    else str(Path(__file__).resolve().parents[3]/"docs/diagrams"))
    import figstyle as f
    if Path("/inputs/thesis-fonts").is_dir():
        f.FONT_DIR = "/inputs/thesis-fonts"
    if "--svg-only" not in sys.argv:
        sys.argv.append("--svg-only")
    tokens = sorted(n for n in rows if n != 1)
    left,right,top,bottom = 115,865,85,340
    max_value = max(row[key+"_macs_per_byte"] for row in rows.values() for key in ("modified","baseline"))
    grid_max = max(5, 5*math.ceil(max_value/5))
    def x(n): return left + 24 + (right-left-48)*(math.log2(n)-2)/7
    def y(v): return bottom - (bottom-top)*v/(grid_max*1.04)
    def path(d,color,width,dash=""):
        dashed = f' stroke-dasharray="{dash}"' if dash else ""
        f.out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dashed}/>')
    for v in range(0,grid_max+1,5):
        path(f"M{left} {y(v)}H{right}","#dddddd",1)
        f.ctext(left-10,y(v),str(v),15,anchor="end")
    for n in tokens:
        f.line(x(n),bottom,x(n),bottom+5)
        f.ctext(x(n),bottom+18,str(n),15)
    f.line(left,top,left,bottom)
    f.line(left,bottom,right,bottom)
    f.ctext(31,210,"Multiply-adds per byte",17,rot=-90)
    f.ctext(53,210,"read from DRAM",17,rot=-90)
    f.ctext((left+right)/2,390,"Prefill prompt length (tokens, log scale, base 2)",17)
    stock_label = "Upstream O3" if variant=="upstream" else "Upstream O3 + RVV scratch fix"
    for key,label,color,legend_x in (("modified","PIM-capable O3","#252525",left),
                                     ("baseline",stock_label,"#244c96",left+260)):
        is_stock = key=="baseline"
        field = key+"_macs_per_byte"
        path("M"+"L".join(f"{x(n):.3f} {y(rows[n][field]):.3f}" for n in tokens),
             color,1.5 if is_stock else 2.7,"7 5" if is_stock else "")
        def marker(px,py):
            radius = 7 if is_stock else 3.8
            fill = "none" if is_stock else color
            f.out.append(f'<circle cx="{px}" cy="{py}" r="{radius}" fill="{fill}" stroke="{color}" stroke-width="1.7"/>')
        for n in tokens:
            marker(x(n),y(rows[n][field]))
        path(f"M{legend_x} 28h42",color,2,"7 5" if is_stock else "")
        marker(legend_x+21,28)
        f.ctext(legend_x+51,28,label,15,anchor="start")
        decode = rows[1][field]
        path(f"M{left} {y(decode)}H{right}",color,1.3,"3 5" if is_stock else "9 7")
        f.ctext(legend_x,54,f"Decode: {decode:.3f} MAC/byte",13,fill=color,anchor="start")
    f.save(str(root/"figure6_1b_stock_comparison"),0,0,890,415,
           "GPT-3 OpenBLAS arithmetic intensity on the PIM-capable and non-PIM O3 CPUs")
