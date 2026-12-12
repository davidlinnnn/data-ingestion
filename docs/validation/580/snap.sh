# Run inside the kind node: docker exec -i NODE sh -s CID LABEL < snap.sh. One snapshot of the container's cgroup and
# of each process's mappings. Prints no environment values except the allocator/thread knobs.
c=$(find /sys/fs/cgroup/kubelet.slice/kubelet-kubepods.slice -maxdepth 3 -type d -name "cri-containerd-$1.scope" | head -1)
echo "=== $2 t=$(date +%s.%N) cg=$c"
[ -n "$c" ] || exit 0
echo "current $(cat $c/memory.current)"; echo "peak $(cat $c/memory.peak)"
cat $c/memory.stat; cat $c/memory.events; cat $c/cpu.stat
for p in $(cat $c/cgroup.procs); do
  echo "--- pid $p"
  grep -E '^(VmRSS|VmHWM|RssAnon|RssFile|RssShmem|Threads):' /proc/$p/status
  cat /proc/$p/smaps_rollup
  tr '\0' '\n' < /proc/$p/environ | grep -E '^(MALLOC_[A-Z_]*|OMP_NUM_THREADS|MKL_NUM_THREADS|OPENBLAS_NUM_THREADS|PYTHONMALLOC|LD_PRELOAD)='
  awk '/^[0-9a-f]+-[0-9a-f]+ /{name=$6} /^Anonymous:/{if($2>0){n++; s+=$2; if(name=="[heap]")h+=$2; if($2>=60000){big++; bs+=$2} else if($2<2048) small+=$2}} END{print "anon_maps",n,"anon_kb",s,"heap_kb",h,"maps_ge_60MB",big,"kb_in_ge_60MB",bs,"kb_in_lt_2MB",small}' /proc/$p/smaps
done
p=$(head -1 $c/cgroup.procs)
awk '/^[0-9a-f]+-[0-9a-f]+ /{split($1,r,"-"); start=r[1]; name=$6}
/^Size:/{size=$2}
/^Anonymous:/{ if($2>0){
  low=substr(start, length(start)-6);
  aligned = (low ~ /^[048c]000000$/);
  b = (name=="[heap]") ? "main-arena" : aligned ? "arena-heap-64MiB-aligned" : (size>=2048) ? "other-ge-2MiB" : "other-lt-2MiB";
  n[b]++; s[b]+=$2 } }
END{for(k in n) printf "MAPS %s n=%d anon_MiB=%.0f\n", k, n[k], s[k]/1024}' /proc/$p/smaps
awk '/^[0-9a-f]+-[0-9a-f]+ /{start=$1; name=$6} /^Size:/{size=$2} /^Anonymous:/{ if($2>0) print "VMA", start, size, $2, (name==""?"-":name) }' /proc/$p/smaps
