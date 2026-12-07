from functools import lru_cache
import configparser

keys = {
    'ticks':'simTicks', 'freq':'simFreq',
    'awake':'system.cpu.numCycles', 'sleep':'system.cpu.quiesceCycles',
    'lq':'system.cpu.lsq0.lqAvgOccupancy', 'sq':'system.cpu.lsq0.sqAvgOccupancy',
    'frl':'system.cpu.rename.LQFullEvents', 'frs':'system.cpu.rename.SQFullEvents',
    'fiew':'system.cpu.iew.lsqFullEvents', 'resch':'system.cpu.lsq0.rescheduledLoads',
    'nlat':'system.cpu.lsq0.loadToUse::samples','lat':'system.cpu.lsq0.loadToUse::mean',
    'commitr':'system.cpu.commitStats0.numLoadInsts','commitw':'system.cpu.commitStats0.numStoreInsts',
    'l1r':'system.cpu.dcache.ReadReq.accesses::cpu.data','l1w':'system.cpu.dcache.WriteReq.accesses::cpu.data',
    'l1rh':'system.cpu.dcache.ReadReq.hits::cpu.data','l1rm':'system.cpu.dcache.ReadReq.misses::cpu.data',
    'l1wh':'system.cpu.dcache.WriteReq.hits::cpu.data','l1wm':'system.cpu.dcache.WriteReq.misses::cpu.data',
    'l1rlat':'system.cpu.dcache.ReadReq.missLatency::cpu.data','l1wlat':'system.cpu.dcache.WriteReq.missLatency::cpu.data',
    'ldisp':'system.cpu.iew.dispLoadInsts','sdisp':'system.cpu.iew.dispStoreInsts',
    'uc_r':'system.cpu.dcache.ReadReq.mshrUncacheable::cpu.data','uc_w':'system.cpu.dcache.WriteReq.mshrUncacheable::cpu.data',
    'l2m':'system.l2cache.demandMisses::total','l2lat':'system.l2cache.demandMissLatency::total',
    'l2dm':'system.l2cache.demandMisses::cpu.data','l2dlat':'system.l2cache.demandMissLatency::cpu.data',
    'l2rm':'system.l2cache.ReadSharedReq.misses::cpu.data','l2rlat':'system.l2cache.ReadSharedReq.missLatency::cpu.data',
    'l2em':'system.l2cache.ReadExReq.misses::cpu.data','l2elat':'system.l2cache.ReadExReq.missLatency::cpu.data',
    'l2pf':'system.l2cache.demandMisses::cpu.dcache.prefetcher','l2ins':'system.l2cache.demandMisses::cpu.inst',
    'mshr_m':'system.l2cache.demandMshrMisses::total','mshr_lat':'system.l2cache.demandMshrMissLatency::total',
    'mshr_dm':'system.l2cache.demandMshrMisses::cpu.data','mshr_dlat':'system.l2cache.demandMshrMissLatency::cpu.data',
    'fence':'system.cpu.commit.membars','inst':'system.cpu.commitStats0.numInsts',
    'clean':'system.membus.transDist::CleanSharedReq', 'inv':'system.membus.transDist::InvalidateReq',
    'quiesce':'system.workload.inst.quiesce', 'llwb':'system.l2cache.writebacks::total',
    'bus_shared':'system.membus.transDist::ReadSharedReq','bus_ex':'system.membus.transDist::ReadExReq',
    'bus_wb':'system.membus.transDist::WritebackDirty',
}
rev = {v:k for k,v in keys.items()}

base='gpt3_v2_ctl_o3_f2'
ov='gpt3_v2_ov_o3_f2'
att='gpt3_att_o3_f2'
pbase='gpt3_v2_ctl_pimfirst_o3_f2'
patt='gpt3_att_pimfirst_o3_f2'
main=[base,ov,att,pbase,patt]
secondary=['gpt3_pt_o3_f2','gpt3_disp_w32_o3_f2','gpt3_disp_w1_o3_f2','gpt3_blas_c_o3_oct']
scrub=['gpt3_hs2_n0_o3','gpt3_hs2_mm_o3','gpt3_hs2_att_o3']

@lru_cache(None)
def read(inputs, run):
    p=inputs/run
    c = configparser.ConfigParser(interpolation=None)
    c.optionxform=str
    c.read(p/'config.ini')
    cpu=c['system.cpu']
    assert cpu['LQEntries']=='32' and cpu['SQEntries']=='32' and cpu['numThreads']=='1'
    period = c.getint(cpu['clk_domain'],'clock')
    assert period==333, (run,period)
    blocks=[]
    b=None
    with (p/'stats.txt').open() as f:
        for i,line in enumerate(f,1):
            if 'Begin Simulation Statistics' in line:
                assert b is None
                b={'startline':i}
            elif 'End Simulation Statistics' in line:
                blocks.append(b)
                b=None
            elif b is not None:
                parts=line.split(maxsplit=2)
                if parts and parts[0] in rev:
                    k=rev[parts[0]]
                    assert k not in b
                    b[k]=float(parts[1]) if '.' in parts[1] else int(parts[1])
    assert b is None and len(blocks)>=8
    for b in blocks[:8]:
        for k in ('ticks','awake','lq','sq','fiew','resch','nlat','lat','commitr','commitw','l1r','l1w','l2m','l2lat','l2dm','l2dlat'):
            assert k in b,(run,k)
        assert b['ticks']%period==0
        assert b['l1r']==b.get('l1rh',0)+b.get('l1rm',0)
        assert b['l1w']==b.get('l1wh',0)+b.get('l1wm',0)
    return blocks,period

def aggregate(inputs, run, sections):
    blocks,period = read(inputs, run)
    selected=[blocks[i-1] for i in sections]
    v={k:sum(b.get(k,0) for b in selected) for k in keys}
    for k in ('lq','sq'):
        v[k]=sum(b[k]*b['ticks'] for b in selected)/v['ticks']
    v['lat']=sum(b['lat']*b['nlat'] for b in selected)/v['nlat']
    v['cycles']=v['ticks']//period
    v['cacheable_commitr']=v['commitr']-v['uc_r']
    v['cacheable_commitw']=v['commitw']-v['uc_w']-v['fence']
    for k in ('frl','frs','fiew','resch','commitr','commitw','l1r','l1w','cacheable_commitr','cacheable_commitw'):
        v[k+'_k']=v[k]*1000/v['cycles']
        v[k+'_awake_k']=v[k]*1000/v['awake']
    for suffix in ('','d','r','e'):
        m=v['l2'+suffix+'m']
        v['avg'+suffix]=v['l2'+suffix+'lat']/m if m else None
        v['mlp'+suffix]=v['l2'+suffix+'lat']/v['ticks']
    for op in ('r','w'):
        v['l1'+op+'avg']=v['l1'+op+'lat']/v['l1'+op+'m'] if v['l1'+op+'m'] else None
    v['mshr_mlp']=v['mshr_lat']/v['ticks']
    v['mshr_dmlp']=v['mshr_dlat']/v['ticks']
    return v
