#!/usr/bin/env bash
# Cost of starting a fresh NDJSON reader and parsing 10k small frames.
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
cat > reader.go <<'GO'
package main
import ("os";"bufio";"encoding/json";"fmt")
func main() {
 s:=bufio.NewScanner(os.Stdin)
 n:=0
 for s.Scan(){var m map[string]any; if json.Unmarshal(s.Bytes(),&m)!=nil{panic("bad input")}; n++}
 fmt.Println(n)
}
GO
go build -o reader reader.go
python3 -c 'print(("{\"type\":\"tool\",\"seq\":10,\"output\":\""+("x"*512)+"\"}\n")*10000,end="")' >events
/usr/bin/time -f 'Go %e s %M KiB' ./reader <events
/usr/bin/time -f 'Node %e s %M KiB' node -e 'console.log(require("fs").readFileSync(0,"utf8").trim().split("\n").map(x=>JSON.parse(x)).length)' <events
/usr/bin/time -f 'Python %e s %M KiB' python3 -c 'import sys,json;print(sum(1 for line in sys.stdin if json.loads(line)))' <events
