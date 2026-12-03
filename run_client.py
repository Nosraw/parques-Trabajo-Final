import argparse
from parques_net.client_cli import main

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=5050)
    a = ap.parse_args()
    main(a.host, a.port)
