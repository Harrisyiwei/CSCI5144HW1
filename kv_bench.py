"""KV-store benchmark: write every key, then read every key back and verify its value.

Usage:
  python kv_bench.py          # set phase, then get phase (read-after-write within one run)
  python kv_bench.py --direct  # hash each key directly to ports 8001, 8002, and 8003
  python kv_bench.py set      # write only
  python kv_bench.py get      # read + verify only, e.g. after restarting the server (durability)
"""
import argparse
from collections import Counter
from router import HashRing
import argparse
import queue
import threading
import time

import requests

from router import HashRing

BASE_URL = "http://127.0.0.1:8000/kv"
RING = None
NUM_THREADS = 3
OPS_PER_THREAD = 100
NUM_KEYS = NUM_THREADS * OPS_PER_THREAD   # keys per phase
PRINT_INTERVAL = 3                        # seconds between intermediate reports
MAX_LOGGED_PROBLEMS = 5                   # print the first few errors/mismatches, count the rest

_local = threading.local()
_log_lock = threading.Lock()
_logged = 0


def log_problem(msg):
    global _logged
    with _log_lock:
        _logged += 1
        if _logged <= MAX_LOGGED_PROBLEMS:
            print(msg)
        elif _logged == MAX_LOGGED_PROBLEMS + 1:
            print("  (further errors/mismatches suppressed; see counts in the results)")


def session():
    # One pooled connection per thread, so we time the store rather than TCP setup.
    # requests.Session is not meant to be shared across threads.
    if not hasattr(_local, 'session'):
        _local.session = requests.Session()
    return _local.session


def kv_store_operation(op_type, key, value, ring=None):
    """Returns 'ok', 'mismatch', or 'error'. For 'get', value is the expected value."""
    base_url = BASE_URL if RING is None else f"http://127.0.0.1:{RING.owner(key)}/kv"
    try:
        base_url = BASE_URL
        if ring is not None:
            base_url = f"http://127.0.0.1:{ring.owner(key)}/kv"
        if op_type == 'set':
            r = session().put(
                f"{base_url}/{key}", json={'value': value}, timeout=30
            )
            r.raise_for_status()
            return 'ok'
        if op_type == 'get':
            r = session().get(f"{base_url}/{key}", timeout=30)
            r.raise_for_status()
            got = r.json().get('value')
            if got == value:
                return 'ok'
            log_problem(f"Mismatch on get '{key}': expected {value!r}, got {got!r}")
            return 'mismatch'
        raise ValueError(f"Invalid operation type: {op_type}")
    except Exception as e:
        log_problem(f"Error during {op_type} for '{key}': {e}")
        return 'error'


class PhaseStats:
    def __init__(self):
        self.lock = threading.Lock()
        self.latencies = []   # successful ops only
        self.mismatch = 0
        self.error = 0
        self.nodes = Counter()


def worker(q, stats, barrier, ring):
    barrier.wait()   # release all workers together
    while True:
        try:
            op, key, value = q.get_nowait()   # avoids the empty()/get() race
        except queue.Empty:
            return
        t0 = time.perf_counter()
        status = kv_store_operation(op, key, value, ring)
        latency = time.perf_counter() - t0
        with stats.lock:
            if status == 'ok':
                stats.nodes[RING.owner(key) if RING else 'router'] += 1
                stats.latencies.append(latency)
            elif status == 'mismatch':
                stats.mismatch += 1
            else:
                stats.error += 1


def monitor(stats, stop):
    # Reads new latencies without consuming them, so the final stats stay complete.
    seen, last = 0, time.perf_counter()
    while not stop.wait(PRINT_INTERVAL):
        with stats.lock:
            window = stats.latencies[seen:]
        now = time.perf_counter()
        if window:
            print(f"  [last {now - last:.1f}s] {len(window) / (now - last):.1f} ops/s, "
                  f"avg latency {1e3 * sum(window) / len(window):.2f} ms")
        seen += len(window)
        last = now


def run_phase(op_type, ring=None, num_threads=DEFAULT_THREADS):
    q = queue.Queue()
    for i in range(NUM_KEYS):
        # For 'set' this is the value to write; for 'get' it is the value we expect back.
        q.put((op_type, f"key_{i}", f"value_{i}"))

    stats = PhaseStats()
    barrier = threading.Barrier(num_threads + 1)
    stop = threading.Event()
    workers = [threading.Thread(target=worker, args=(q, stats, barrier, ring))
               for _ in range(num_threads)]
    mon = threading.Thread(target=monitor, args=(stats, stop), daemon=True)

    for t in workers:
        t.start()
    mon.start()
    barrier.wait()
    t0 = time.perf_counter()
    for t in workers:
        t.join()
    elapsed = time.perf_counter() - t0
    stop.set()
    mon.join()
    return stats, elapsed


def report(name, stats, elapsed):
    lats = sorted(stats.latencies)
    ok = len(lats)
    failed = stats.mismatch + stats.error
    attempts = ok + failed
    error_rate = 100 * failed / attempts if attempts else 0.0
    avg = 1e3 * sum(lats) / ok if ok else float('nan')
    p99 = 1e3 * lats[int(0.99 * (ok - 1))] if ok else float('nan')
    error_rate = 100 * (stats.error + stats.mismatch) / (ok + stats.error + stats.mismatch)

    print(f"{name}: ok={ok} mismatch={stats.mismatch} error={stats.error} "
          f"time={elapsed:.2f}s throughput={ok / elapsed:.1f} ops/s "
          f"avg={avg:.2f} ms p99={p99:.2f} ms error_rate={error_rate:.2f}%")

    print(f"  Successful requests by node: {dict(sorted(stats.nodes.items()))}")
    return ok


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phases', nargs='*', default=['set', 'get'])
    parser.add_argument('--backends', type=int, nargs=3)
    parser.add_argument('--threads', type=int, default=NUM_THREADS)
    parser.add_argument('--keys', type=int, default=NUM_KEYS)

    args = parser.parse_args()
    phases = args.phases

    if any(p not in ('set', 'get') for p in phases) or len(set(phases)) != len(phases):
        parser.error('Use set and/or get once each')

    if args.threads < 1 or args.keys < 1:
        parser.error('Threads and keys must be positive')

    if args.backends:
        if len(set(args.backends)) != 3 or any(not 1 <= p <= 65535 for p in args.backends):
            parser.error('Use three distinct valid backend ports')

        RING = HashRing(args.backends)

    NUM_THREADS, NUM_KEYS = args.threads, args.keys

    results = {}

    for phase in phases:
        # print(f"Running {phase} phase on {NUM_KEYS} keys with {NUM_THREADS} threads...")
        # stats, elapsed = run_phase(phase, ring)
        print(f"Running {phase} phase on {NUM_KEYS} keys with {args.threads} threads...")
        stats, elapsed = run_phase(phase, ring, num_threads=args.threads)
        results.append((phase, stats, elapsed))

    print("\nFinal Results:")
    total_ok, total_time = 0, 0.0

    for phase, (stats, elapsed) in results.items():
        total_ok += report(phase.upper(), stats, elapsed)
        total_failed += stats.mismatch + stats.error
        total_time += elapsed

    # Each successful request counts once: no multiplier.
    print(f"TOTAL: {total_ok} successful ops in {total_time:.2f}s "
          f"({total_ok / total_time:.1f} ops/s), error_rate={total_error_rate:.2f}%")

    total_attempted = NUM_KEYS * len(phases)
    total_latency = sum(sum(stats.latencies) for stats, _ in results.values())
    avg = 1000 * total_latency / total_ok if total_ok else float('nan')

    print(f"Overall average latency: {avg:.2f} ms; "
          f"error rate: {100 * (total_attempted - total_ok) / total_attempted:.2f}%")

    sys.exit(0 if total_ok == total_attempted else 1)