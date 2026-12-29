#!/usr/bin/env bash
# Local checks for scripts/resolve.py.
#
# Usage: tests/test_resolve.sh <LoopWorkspace checkout with submodules> <customization patch checkout>
#
# The workspace is reset and modified. Use a scratch clone of a base branch
# (for example main) that tracks no builder files. Submodules must be checked out.
set -u

WS="$(cd "$1" && pwd)"
PATCHES="$(cd "$2" && pwd)"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CAT="$HERE/catalog.json"
RES="$HERE/scripts/resolve.py"
BRANCH="${BRANCH:-main}"
STATE="$WS/lnl-customizations.json"
SYN="$(mktemp -t lnlsyn).json"
fails=0

if git -C "$WS" ls-files | grep -Eq '^patches/lnl-|^lnl-customizations.json'; then
    echo "The workspace tracks builder files. Check out a base without them (for example main) first."
    exit 2
fi

reset_ws() {
    git -C "$WS" reset -q --hard
    git -C "$WS" submodule foreach --recursive "git reset -q --hard && git clean -fdq" >/dev/null 2>&1
    git -C "$WS" clean -fdq -e patches -e lnl-customizations.json
    rm -f "$STATE"
    find "$WS/patches" -maxdepth 1 -name 'lnl-*' -delete 2>/dev/null
}

resolve() {
    python3 "$RES" --catalog "$CAT" --patch-source "$PATCHES" --workspace "$WS" \
        --branch "$BRANCH" --state "$STATE" "$@"
}

check() {  # check <name> <expected rc> <actual rc>
    if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1 (expected rc $2, got $3)"; fails=$((fails+1)); fi
}

pass_or_fail() {  # pass_or_fail <name> <command...>
    local name="$1"; shift
    if "$@"; then echo "PASS $name"; else echo "FAIL $name"; fails=$((fails+1)); fi
}

consumer_apply() {  # apply everything in patches/ in order on a clean tree, as a build does
    git -C "$WS" reset -q --hard
    git -C "$WS" submodule foreach --recursive "git reset -q --hard && git clean -fdq" >/dev/null 2>&1
    git -C "$WS" clean -fdq -e patches -e lnl-customizations.json
    (cd "$WS" && shopt -s nullglob && git apply --allow-empty --whitespace=nowarn ./patches/*)
}

installed_names() {
    python3 -c 'import json,sys;print(",".join(i["name"] for i in json.load(open(sys.argv[1]))["installed"]))' "$STATE"
}

selection_names() {
    python3 -c 'import json,sys;print(",".join(json.load(open(sys.argv[1]))["selection"]))' "$STATE"
}

# 1. status writes nothing
reset_ws
resolve >/dev/null; check "status exits 0" 0 $?
pass_or_fail "status writes no state" test ! -f "$STATE"

# 2. a selection applies, and the build-style check passes on a clean tree
reset_ws
resolve --select "no_auth,override_sens,profiles,basal_lock,remote_carb_edit" >/dev/null; check "set exits 0" 0 $?
consumer_apply >/dev/null 2>&1; check "build-style apply of the written patches" 0 $?

# 3. running the stored selection again gives the same set
before=$(installed_names)
resolve --select "$(selection_names)" >/dev/null; check "update exits 0" 0 $?
pass_or_fail "update keeps the installed set" test "$before" = "$(installed_names)"

# 4. meal_week applies on main
reset_ws
resolve --select "meal_week" >/dev/null; check "meal_week exits 0" 0 $?

# 5. a conflicting pair fails, names the conflict and leaves the state as it was
reset_ws
resolve --select "no_auth" >/dev/null; check "baseline set exits 0" 0 $?
out=$(resolve --select "low_carb_limit,high_carb_limit" 2>&1); rc=$?
check "conflicting pair exits 1" 1 $rc
if echo "$out" | grep -q "high_carb_limit"; then echo "PASS conflict is named"; else echo "FAIL conflict not named"; fails=$((fails+1)); fi
pass_or_fail "state kept after failure" test "$(installed_names)" = "no_auth"

# 6. an unknown name is refused
reset_ws
resolve --select "no_auth,gone" >/dev/null 2>&1; check "unknown name exits 2" 2 $?
pass_or_fail "unknown name writes no state" test ! -f "$STATE"

# 7. combined variant: one patch covers two customizations, used only when both are selected
cat > "$SYN" <<'JSON'
{"schema":1,"warning":["w"],"customizations":[
 {"name":"no_auth","title":"na","notes":[],"variants":[
   {"file":"no_auth/no_auth.patch","provides":["no_auth","override_sens"]},
   {"file":"no_auth/no_auth.patch"}]},
 {"name":"override_sens","title":"os","notes":[],"variants":[{"file":"override_sens/override_sens.patch"}]}]}
JSON
reset_ws
python3 "$RES" --catalog "$SYN" --patch-source "$PATCHES" --workspace "$WS" --branch "$BRANCH" --state "$STATE" --select "no_auth,override_sens" >/dev/null
check "combined variant set exits 0" 0 $?
pass_or_fail "combined variant covers both" test "$(installed_names)" = "no_auth"
pass_or_fail "stored selection has both names" test "$(selection_names)" = "no_auth,override_sens"
reset_ws
python3 "$RES" --catalog "$SYN" --patch-source "$PATCHES" --workspace "$WS" --branch "$BRANCH" --state "$STATE" --select "no_auth" >/dev/null
check "plain variant used alone" 0 $?
pass_or_fail "alone uses the plain variant" python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));assert d["installed"][0]["provides"]==["no_auth"]' "$STATE"

rm -f "$SYN"
reset_ws

# 8. ci_scripts/ belongs to the branch
resolve --select "no_auth" >/dev/null 2>&1
pass_or_fail "ci_scripts left as it was" test -z "$(git -C "$WS" status --porcelain -- ci_scripts)"
reset_ws

# 9. an empty set removes the builder's files
resolve --mode set --select "no_auth" >/dev/null 2>&1
resolve --mode set --select "" >/dev/null 2>&1; check "remove all exits 0" 0 $?
pass_or_fail "remove all leaves no builder files" test -z "$(ls "$WS/patches" 2>/dev/null | grep '^lnl-')$(ls "$STATE" 2>/dev/null)"
reset_ws

echo
if [ $fails -eq 0 ]; then echo "all checks passed"; else echo "$fails check(s) failed"; fi
exit $fails
