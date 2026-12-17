"""Measure RGB-to-HSV latency on this machine (not camera or end-to-end latency)."""
import statistics
import time
import numpy as np
from small_item_classifier.config import load_config
from small_item_classifier.vision import HSVClassifier


def main():
    image = np.full((240, 240, 3), 255, dtype=np.uint8)
    image[80:160, 80:160] = (255, 0, 0)
    classifier = HSVClassifier(load_config()["classifier"])
    timings = []
    for _ in range(500):
        start = time.perf_counter_ns()
        classifier.classify(image)
        timings.append((time.perf_counter_ns() - start) / 1e6)
    timings.sort()
    print(f"median={statistics.median(timings):.3f}ms p95={timings[int(len(timings)*.95)]:.3f}ms")


if __name__ == "__main__":
    main()
