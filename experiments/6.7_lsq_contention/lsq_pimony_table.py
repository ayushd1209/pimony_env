from lsq_pimony_stats import aggregate, base, ov, att, pbase, patt, secondary, scrub
import argparse
import csv
from pathlib import Path

# Rate and total definitions for the downloadable table.
metrics = [
    ('ticks', 'simTicks', 'ticks', 'simTicks'),
    ('cycles','elapsed cycles','cycles','simTicks / clock period (333 ticks/cycle)'),
    ('awake','awake cycles','cycles','system.cpu.numCycles'),
    ('sleep','quiesce cycles','cycles','system.cpu.quiesceCycles'),
    ('launch','architectural PIM launches','instructions','The benchmark issues 3 GEMV slabs per Q, K and V, or 640 dispatches per slab. Section 2 issues zero launches. The four matmul sections issue 25 GEMVs or 21760 dispatches.'),
    ('lq','lqAvgOccupancy','fraction of 32 entries','system.cpu.lsq0.lqAvgOccupancy weighted by elapsed ticks from block values printed to 0.01'),
    ('sq','sqAvgOccupancy','fraction of 32 entries','system.cpu.lsq0.sqAvgOccupancy weighted by elapsed ticks from block values printed to 0.01'),
    ('frl','LQFullEvents','events','system.cpu.rename.LQFullEvents'),
    ('frs','SQFullEvents','events','system.cpu.rename.SQFullEvents'),
    ('fiew','lsqFullEvents','events','system.cpu.iew.lsqFullEvents'),
    ('resch','rescheduledLoads','events','system.cpu.lsq0.rescheduledLoads'),
    ('nlat','loadToUse::samples','loads','system.cpu.lsq0.loadToUse::samples'),
    ('lat','loadToUse::mean','cycles','system.cpu.lsq0.loadToUse::mean weighted by loadToUse::samples'),
    ('commitr','all committed load micro-ops','micro-ops','system.cpu.commitStats0.numLoadInsts'),
    ('commitw','all committed store micro-ops','micro-ops','system.cpu.commitStats0.numStoreInsts'),
    ('uc_r','uncacheable ReadReq','requests','system.cpu.dcache.ReadReq.mshrUncacheable::cpu.data. Each launch and each scalar MMIO read sends one accepted request in these benchmarks'),
    ('uc_w','uncacheable WriteReq','requests','system.cpu.dcache.WriteReq.mshrUncacheable::cpu.data. Each scalar acknowledgment store sends one accepted request'),
    ('fence','committed full barriers','micro-ops','system.cpu.commit.membars. The QKV PIM binaries execute store-like cache-maintenance barriers (329 cleans + 720 invalidates for GEMV, 320 cleans for dispatch)'),
    ('cacheable_commitr','ordinary committed loads (reconstructed)','micro-ops','numLoadInsts minus launch and MMIO reads, cross-checked against L1D uncached ReadReq'),
    ('cacheable_commitw','ordinary committed stores (reconstructed)','micro-ops','numStoreInsts minus completion MMIO writes and store-like cache-maintenance barriers in this benchmark'),
    ('l1r','cacheable L1D ReadReq','requests','system.cpu.dcache.ReadReq.accesses::cpu.data (hits + misses)'),
    ('l1w','cacheable L1D WriteReq','requests','system.cpu.dcache.WriteReq.accesses::cpu.data (hits + misses)'),
    ('l1rm','cacheable L1D ReadReq misses','misses','system.cpu.dcache.ReadReq.misses::cpu.data'),
    ('l1wm','cacheable L1D WriteReq misses','misses','system.cpu.dcache.WriteReq.misses::cpu.data'),
    ('l1ravg','cacheable L1D ReadReq mean miss latency','ticks/miss','sum of system.cpu.dcache.ReadReq.missLatency::cpu.data / sum of ReadReq.misses::cpu.data'),
    ('l1wavg','cacheable L1D WriteReq mean miss latency','ticks/miss','sum of system.cpu.dcache.WriteReq.missLatency::cpu.data / sum of WriteReq.misses::cpu.data'),
    ('l2m','L2 demand misses (all requestors)','misses','system.l2cache.demandMisses::total'),
    ('l2dm','L2 demand misses (CPU data)','misses','system.l2cache.demandMisses::cpu.data'),
    ('l2pf','L2 demand misses (L1D prefetcher requestor)','misses','system.l2cache.demandMisses::cpu.dcache.prefetcher'),
    ('l2lat','L2 demand miss ticks (all requestors)','ticks','system.l2cache.demandMissLatency::total'),
    ('l2dlat','L2 demand miss ticks (CPU data)','ticks','system.l2cache.demandMissLatency::cpu.data'),
    ('avg','L2 mean demand miss latency (all requestors)','ticks/miss','sum of demandMissLatency::total / sum of demandMisses::total at system.l2cache'),
    ('avgd','L2 mean demand miss latency (CPU data)','ticks/miss','sum of demandMissLatency::cpu.data / sum of demandMisses::cpu.data at system.l2cache'),
    ('avgr','L2 ReadSharedReq mean miss latency (CPU data)','ticks/miss','sum of ReadSharedReq.missLatency::cpu.data / sum of ReadSharedReq.misses::cpu.data at system.l2cache'),
    ('mlp','L2 demand miss target MLP (all requestors)','mean outstanding targets','sum of system.l2cache.demandMissLatency::total / sum of simTicks. The estimate counts completed targets, including merged targets'),
    ('mlpd','L2 demand miss target MLP (CPU data)','mean outstanding targets','sum of system.l2cache.demandMissLatency::cpu.data / sum of simTicks. The estimate counts completed targets, including merged targets'),
    ('mshr_mlp','L2 demand MSHR parallelism (all requestors)','mean outstanding misses','sum of system.l2cache.demandMshrMissLatency::total / sum of simTicks. The estimate counts latency for initial targets'),
    ('mshr_dmlp','L2 demand MSHR parallelism (CPU data)','mean outstanding misses','sum of system.l2cache.demandMshrMissLatency::cpu.data / sum of simTicks. The estimate counts latency for initial targets'),
    ('bus_shared','memory-bus ReadSharedReq','requests','system.membus.transDist::ReadSharedReq including demand and downstream prefetch traffic'),
    ('bus_wb','memory-bus WritebackDirty','requests','system.membus.transDist::WritebackDirty including evictions'),
]
for k, label, unit in [
    ('frl','rename LQ-full events','events'),('frs','rename SQ-full events','events'),
    ('fiew','IEW LSQ-full events','events'),('resch','rescheduled loads','events'),
    ('cacheable_commitr','ordinary committed load throughput','micro-ops'),
    ('cacheable_commitw','ordinary committed store throughput','micro-ops'),
    ('l1r','cacheable L1D ReadReq throughput','requests'),
    ('l1w','cacheable L1D WriteReq throughput','requests'),
]:
    for suffix, denom, source in [('_k','elapsed','simTicks / 333'),('_awake_k','awake','system.cpu.numCycles')]:
        metrics.append((k+suffix,label+' per 1000 '+denom+' cycles',unit+'/1000 '+denom+' cycles',
                        '1000 x corresponding count / ('+source+')'))

cases = []
for r,ref,pol in [(base,base,'MEM_FIRST'),(ov,base,'MEM_FIRST'),(att,base,'MEM_FIRST'),
                  (pbase,pbase,'PIM_FIRST'),(patt,pbase,'PIM_FIRST')]:
    cases.append(('Post-fence-fix interference',r,ref,pol,[(1,),(2,),(1,2)]))
for r in secondary:
    cases.append(('Implementation comparison (work differs)',r,secondary[0],'MEM_FIRST',[(1,),(2,),(1,2),(1,3,5,7)]))
for r in scrub:
    cases.append(('Cache-scrubbed overlap cross-check',r,scrub[0],'MEM_FIRST',[(1,),(2,),(1,2)]))

def calc(inputs, run, sec):
    v=aggregate(inputs, run, sec)
    if run == secondary[3]:
        v['launch']=0
        assert v['uc_r']==v['uc_w']==v['fence']==0
    else:
        disp = run in secondary[1:3]
        counts = {1:5760,3:1920,5:7680,7:6400} if disp else {1:9,3:3,5:3,7:10}
        v['launch']=sum(counts.get(n,0) for n in sec)
        completes = v['launch']//32 if run == secondary[1] else v['launch']
        assert v['uc_r'] == v['launch']+2*completes,(run,sec,v)
        assert v['uc_w'] == completes
        expected_fences = {1:320,2:0,3:320,5:320,7:1280} if disp else {1:1049,2:0,3:563,5:1283,7:2090}
        assert v['fence']==sum(expected_fences[n] for n in sec), (run, sec, v['fence'])
    assert v['commitr']==v['nlat'],(run,sec)
    assert v['l2m']==v['l2dm']+v['l2pf']+v['l2ins'],(run,sec)
    return v

def number(n):
    if n is None:
        return ''
    if isinstance(n,int) or int(n)==n:
        return str(int(n))
    return format(n,'.13g')

headers=['comparison','policy','run','section','stats_blocks','metric','unit','value','reference_run','reference_value','relative_change_pct','source_or_derivation']
names={(1,):'LN1 + QKV',(2,):'attention',(1,2):'LN1 + QKV + attention',(1,3,5,7):'four matmul sections'}
def main():
    parser = argparse.ArgumentParser(description="Rebuild the historical LSQ comparison.")
    parser.add_argument("inputs", type=Path, help="directory of per-run stats.txt and config.ini files")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows=[]
    for study,run,ref,policy,intervals in cases:
        for sec in intervals:
            v=calc(args.inputs, run, sec)
            b=calc(args.inputs, ref, sec)
            for k,metric,unit,source in metrics:
                x,y=v[k],b[k]
                pct=100*(x/y-1) if x is not None and y else None
                rows.append([study,policy,run,names[sec],'+'.join(map(str,sec)),metric,unit,
                             number(x),ref,number(y),number(pct),source])
    dest=args.output
    with dest.open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)
    print(f'{dest.name}: {len(rows)} metric rows, {len(cases)} runs, {len(metrics)} metrics.')


if __name__ == "__main__":
    main()
