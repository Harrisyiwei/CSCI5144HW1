# Single-Server Key-Value Store

A Python server that stores, reads, and deletes key-value pairs. It supports concurrent requests, saves data to disk, and logs operations with timestamps.

## Files

- `server.py`: the server.
- `kv_bench.py`: tests writes and reads and measures performance.
- `Dockerfile`: builds the Docker image and starts the server.
- `.dockerignore`: excludes local files from the Docker build context.
- `.gitignore`: excludes local files from GitHub.

Use these filenames when saving the downloaded Python files.

## Setup (macOS)

## Coding Assignment 4

## Overview

This project implements a three-node distributed key-value store
using consistent hashing. Each backend runs its own copy of
server.py with a separate JSON snapshot and log.

The benchmark distributes requests directly across the three
backends using the existing consistent hash ring. The original
router is also supported.

The server uses HTTP/1.1 to allow connections to be reused
between requests.

## Requirements

- Python 3
- requests

Install the benchmark dependency:

```sh
python -m pip install -r requirements.txt
```

## Run the system

Start each backend in a separate terminal:

```sh
python server.py --host 127.0.0.1 --port 8001 --data data/hw4/store1.json --log logs/hw4/store1.log
python server.py --host 127.0.0.1 --port 8002 --data data/hw4/store2.json --log logs/hw4/store2.log
python server.py --host 127.0.0.1 --port 8003 --data data/hw4/store3.json --log logs/hw4/store3.log
```

Once all three backends are listening, run the benchmark
in a separate terminal:

```sh
python kv_bench.py --backends 8001 8002 8003
```

By default, the benchmark uses three client threads to write
300 keys and read all 300 keys back to verify their values.

Both phases should report `ok=300 mismatch=0 error=0`.

## Benchmark different thread counts

With all three backends running:

```sh
python kv_bench.py --backends 8001 8002 8003 --threads 3 --keys 3000
python kv_bench.py --backends 8001 8002 8003 --threads 6 --keys 3000
python kv_bench.py --backends 8001 8002 8003 --threads 12 --keys 3000
python kv_bench.py --backends 8001 8002 8003 --threads 24 --keys 3000
python kv_bench.py --backends 8001 8002 8003 --threads 48 --keys 3000
```

Each run performs 3000 PUT operations followed by 3000 GET
operations.

The benchmark reports throughput, average latency, p99 latency,
error rate, and successful requests by node.

- Throughput: successful requests divided by elapsed time.
- Average latency: average duration of successful requests.
- Error rate: percentage of failed requests or incorrect values.

## Benchmark results

Tests were run locally on a MacBook Air with three KV stores.

| Threads | PUT (ops/s) | GET (ops/s) | Overall (ops/s) | Avg latency (ms) | Error rate |
|---:|---:|---:|---:|---:|---:|
| 3 | 1580.8 | 2869.8 | 2038.7 | 1.47 | 0.00% |
| 6 | 1655.9 | 2655.1 | 2039.7 | 2.93 | 0.00% |
| 12 | 1864.9 | 2881.3 | 2264.3 | 5.28 | 0.00% |
| 24 | 1933.1 | 2535.4 | 2193.7 | 10.90 | 0.00% |
| 48 | 2034.4 | 2899.3 | 2391.0 | 19.95 | 0.00% |

All 30000 operations across the five tests completed with
zero errors and zero mismatches.

The highest throughput was 2391.0 ops/s with 48 threads.
The lowest average latency was 1.47 ms with 3 threads.
Increasing the thread count generally improved throughput
but also increased average latency.

### Key distribution

| Backend | Keys |
|---|---:|
| 8001 | 968 |
| 8002 | 948 |
| 8003 | 1084 |
| Total | 3000 |

The full benchmark output is included in benchmark-results.txt.

## Backend failure

During a 300-key test, stopping the backend on port 8001
resulted in 196 successful requests and 104 errors per phase,
giving an error rate of 34.67%.

After restarting the backend, the benchmark completed with
zero errors.

The current implementation distributes keys without replication.
The remaining backends can continue processing their assigned
keys when another backend becomes unavailable.

## Limitations

Each successful PUT operation saves the dictionary to disk.
This limits write throughput as the number of keys increases.

Future improvements could include more efficient disk writes
and replication to improve availability.

## File manifest

- `server.py`: key-value store implementation.
- `kv_bench.py`: distributed benchmark and performance measurements.
- `router.py`: consistent hashing and request routing.
- `rebalance.py`: key migration between backends.
- `requirements.txt`: benchmark dependency.
- `benchmark-results.txt`: benchmark output.
- `Dockerfile`: builds the server Docker image.
- `.dockerignore`: Docker build exclusions.
- `.gitignore`: Git exclusions.
- `README.md`: setup instructions and benchmark results.