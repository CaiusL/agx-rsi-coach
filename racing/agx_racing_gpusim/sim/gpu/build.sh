#!/bin/bash
# build.sh: GPU simulator libraries. Portable across NVIDIA GPUs (no arch-specific intrinsics; warp-packed kernels assume
# warpSize = 32, true for every NVIDIA GPU). ARCH selects targets:
#   ARCH=native (default): the compute capability of GPU 0 (nvidia-smi), SASS only - fastest build;
#   ARCH=all: fatbin for every supported arch in sm_70..120 (CUDA 13: 75 80 86 89 90 100 103 120) + compute_<max> PTX for JIT;
#   ARCH="80 90": explicit list.
# FP64 builds (libfsim_f64, libfsimrace2_f64) run on any GPU but are slow on consumer/workstation cards (FP64 1/32-1/64
# rate): use them only as the verification reference (selftest.py, exact.py).
set -e
cd "$(dirname "$0")"
ARCH=${ARCH:-native}
if [ "$ARCH" = native ]; then
  ARCH=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader -i 0 | tr -d '.')
elif [ "$ARCH" = all ]; then
  # every architecture this nvcc supports among 70..120 (CUDA 13 dropped sm_70 Volta; CUDA 12.x still builds it)
  ARCH=""
  for a in 70 75 80 86 89 90 100 103 120; do nvcc --list-gpu-arch 2>/dev/null | grep -qx "compute_$a" && ARCH="$ARCH $a"; done
fi
GEN=""; MAX=0
for a in $ARCH; do GEN="$GEN -gencode arch=compute_$a,code=sm_$a"; [ $a -gt $MAX ] && MAX=$a; done
GEN="$GEN -gencode arch=compute_$MAX,code=compute_$MAX"
F="-O3 -shared -Xcompiler -fPIC $GEN"
echo "building for: $ARCH (+PTX compute_$MAX)"
nvcc $F -DREAL=float  -DLB_MIN=4 -DPREF -DLOCALST -use_fast_math fsim.cu -o libfsim_f32.so
nvcc $F -DREAL=float  -DLB_MIN=4 -DPREF -DLOCALST                fsim.cu -o libfsim_f32acc.so
nvcc $F -DREAL=double -DLB_MIN=2 -DPREF -DLOCALST                fsim.cu -o libfsim_f64.so
nvcc $F -DREAL=float  -DRB=160 -DLB_RACE=3 -DPREF -use_fast_math fsim_race.cu -o libfsimrace_f32.so
nvcc $F -DREAL=double -DRB=160 -DLB_RACE=1 -DPREF                fsim_race.cu -o libfsimrace_f64.so
nvcc $F -DREAL=float  -DLB_R2=3 -DPREF -use_fast_math            fsim_race2.cu -o libfsimrace2_f32.so
nvcc $F -DREAL=float  -DLB_R2=3 -DPREF -DOBS_HALF -use_fast_math fsim_race2.cu -o libfsimrace2_f32h.so
nvcc $F -DREAL=double -DLB_R2=1 -DPREF                           fsim_race2.cu -o libfsimrace2_f64.so
