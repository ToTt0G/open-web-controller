"""Summarize a py-spy raw (collapsed-stack) profile: python -m bench.profile_summary prof.txt"""

import collections
import sys


def main(path, top=25):
    self_c, incl, tot = collections.Counter(), collections.Counter(), 0
    for line in open(path):
        stack, _, n = line.rstrip().rpartition(" ")
        n = int(n)
        tot += n
        frames = stack.split(";")
        self_c[frames[-1]] += n
        for f in set(frames):
            incl[f] += n
    print("samples", tot)
    print("-- self")
    for k, v in self_c.most_common(top):
        print(f"{v / tot * 100:5.1f}% {k[:140]}")
    print("-- inclusive")
    for k, v in incl.most_common(top * 2):
        print(f"{v / tot * 100:5.1f}% {k[:140]}")


if __name__ == "__main__":
    main(sys.argv[1])
