import re, sys
# L1D CleanShared: request arrival ('access for') -> response ('Handling response'); report overlap and spacing
for path in sys.argv[1:]:
    ev = []
    for l in open(path):
        if 'system.cpu.dcache' not in l or 'CleanShared' not in l: continue
        t = int(l.split(':')[0])
        a = re.search(r'\[([0-9a-f]+):', l).group(1)
        if 'access for CleanSharedReq' in l: ev.append((t, +1, a))
        elif 'Handling response CleanSharedResp' in l: ev.append((t, -1, a))
    ev.sort(key=lambda e: (e[0], e[1]))
    cur = mx = 0; starts = [e[0] for e in ev if e[1] > 0]; ends = [e[0] for e in ev if e[1] < 0]
    for _, d, _ in ev: cur += d; mx = max(mx, cur)
    rt = [(e - s) / 333 for s, e in zip(starts, ends)]
    sp = [(b - a) / 333 for a, b in zip(starts, starts[1:])]
    gap = [(s - e) / 333 for e, s in zip(ends, starts[1:])]
    print(f"{path.split('/')[-2]:12s} n={len(starts):3d} max_outstanding={mx} "
          f"L1_roundtrip_cyc={sum(rt)/len(rt):.1f} start_spacing_cyc={sum(sp)/max(len(sp),1):.1f} "
          f"resp_to_next_access_cyc(min/med)={min(gap):.0f}/{sorted(gap)[len(gap)//2]:.0f}")
