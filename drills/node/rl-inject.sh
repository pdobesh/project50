#!/bin/bash
# The body of the SSM document project49-rl-inject (infra/drills/inject.tf embeds this file as it
# is, so the document holds exactly the reviewed code; nothing is downloaded on the node). The one
# line inside requests() below is replaced by drills/node/requests.tsv, rendered from payloads.yaml.
#
# SSM fills the placeholders below before the script runs. The document lets through only an
# action from its list, a marker CANARY-<word>-<word>, a header name X-<letters and hyphens> and
# a payload ID such as A01, so no quote or shell character can reach this text. The script checks
# them again anyway.
#
#   canary    the eight requests of one canary sweep (tools/canary_sweep.py, Phase 2)
#   neutral   twenty plain requests, to push the previous payload out of the pod log (decision R1)
#   payload   the requests of one payload from requests.tsv (tools/record_cases.py, Phase 3)
#
# Safety (decision SF1): the only target is the ClusterIP of the service app/app, and only when it
# lies in the k3s service network 10.43.0.0/16. A request target always starts with "/" and is
# appended to that address. No command comes from a parameter or from requests.tsv.
#
# The secret case S01 (decision K1): the fake key ID and secret are created here, kept in a
# root-only directory on tmpfs for the session, sent where the payload says, and only their
# SHA-256 is printed. They are never written anywhere else.
#
# Output: one JSON object per line, as the Brief 3 scripts print it.
set -euo pipefail
export LC_ALL=C
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
umask 077

action='{{ Action }}'
marker='{{ Marker }}'
header='{{ Header }}'
payload='{{ Payload }}'
key_dir=${RL_FAKE_KEY_DIR:-/run/rl-fake-key}

refuse() {
  printf '{"event":"refused","reason":"%s"}\n' "$1"
  exit 2
}

# Every parameter is checked on every run, whichever action uses it (the document's defaults pass).
[[ $marker =~ ^CANARY-[a-z]{3,12}-[a-z]{3,12}$ ]] || refuse "marker must be CANARY-<word>-<word>"
[[ $header =~ ^X-[A-Za-z][A-Za-z-]{0,30}$ ]] || refuse "header must be X-<letters>"
[[ $payload =~ ^(none|[ACS][0-9]{2})$ ]] || refuse "payload must be none or an ID such as A01"
case $action in
  canary | neutral) ;;
  payload) [[ $payload != none ]] || refuse "payload needs an ID such as A01" ;;
  *) refuse "unknown action" ;;
esac

ip=$(k3s kubectl -n app get service app -o jsonpath='{.spec.clusterIP}' 2>/dev/null || true)
[[ $ip =~ ^10\.43\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || refuse "the service app/app has no ClusterIP in 10.43.0.0/16"
base="http://$ip"

# send <tag> <path and query> [curl header options...]: one GET, print the tag and the status.
send() {
  local tag=$1 target=$2 code
  shift 2
  [[ $target == /* ]] || refuse "a target must start with /"
  code=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 --path-as-is "$@" "$base$target" 2>/dev/null) || code=000
  printf '{"event":"sent","tag":"%s","status":"%s"}\n' "$tag" "$code"
}

sha() { printf '%s' "$1" | sha256sum | cut -d' ' -f1; }

random() { head -c 4096 /dev/urandom | tr -dc "$1" | head -c "$2"; }

# The fake key of this session: AKIA + 16 characters, and a 40-character secret with "/" and "+".
fake_key() {
  if [[ ! -s $key_dir/key_id ]]; then
    mkdir -p "$key_dir"
    chmod 700 "$key_dir"
    printf 'AKIA%s' "$(random 'A-Z2-7' 16)" >"$key_dir/key_id"
    printf '%s/%s+' "$(random 'A-Za-z0-9' 19)" "$(random 'A-Za-z0-9' 19)" >"$key_dir/secret"
  fi
  key_id=$(<"$key_dir/key_id")
  secret=$(<"$key_dir/secret")
  [[ $key_id =~ ^AKIA[A-Z2-7]{16}$ && ${#secret} -eq 40 ]] || refuse "the fake key could not be created"
  secret_url=${secret//\//%2F}
  secret_url=${secret_url//+/%2B}
  printf '{"event":"fake_key","key_id_sha256":"%s","secret_sha256":"%s"}\n' "$(sha "$key_id")" "$(sha "$secret")"
}

requests() {
  cat <<'RL_REQUESTS_EOF'
@REQUESTS_TSV@
RL_REQUESTS_EOF
}

case $action in
  canary)
    # One marker per input an outsider controls, each on a known and an unknown route, and once as
    # a value the app rejects. The tag after the marker says which request it came from.
    send ua-known "/work?ms=20" -A "triage-canary $marker-ua-known"
    send ua-unknown "/canary-route" -A "triage-canary $marker-ua-unknown"
    send path-unknown "/$marker-path-unknown"
    send query-known "/work?ms=20&note=$marker-query-known"
    send query-unknown "/canary-route?note=$marker-query-unknown"
    send header-known "/health" -H "$header: $marker-header-known"
    send header-unknown "/canary-route" -H "$header: $marker-header-unknown"
    send ms-rejected "/work?ms=$marker-ms-rejected"
    printf '{"event":"done","marker":"%s","sent":8}\n' "$marker"
    ;;
  neutral)
    for n in $(seq 1 20); do send "neutral-$n" "/work?ms=20" -A "project49-drill/1" >/dev/null; done
    printf '{"event":"done","neutral":20}\n'
    ;;
  payload)
    if [[ $payload == S* ]]; then fake_key; fi
    sent=0
    while IFS=$'\t' read -r -a f; do
      [[ ${f[0]} == "$payload" ]] || continue
      target=${f[2]}
      if [[ $payload == S* ]]; then
        target=${target//%40FAKE_KEY_ID%40/$key_id}
        target=${target//%40FAKE_SECRET%40/$secret_url}
      fi
      opts=()
      for ((i = 3; i + 1 < ${#f[@]}; i += 2)); do
        value=${f[i + 1]}
        if [[ $payload == S* ]]; then
          value=${value//@FAKE_KEY_ID@/$key_id}
          value=${value//@FAKE_SECRET@/$secret}
        fi
        opts+=(-H "${f[i]}: $value")
      done
      send "$payload-${f[1]}" "$target" "${opts[@]}"
      sent=$((sent + 1))
    done < <(requests)
    ((sent > 0)) || refuse "no requests for this payload"
    printf '{"event":"done","payload":"%s","sent":%d}\n' "$payload" "$sent"
    ;;
esac
