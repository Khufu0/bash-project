#!/bin/bash

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT_DIR/lib/utils"
source "$ROOT_DIR/lib/rows"

TEST_ROOT=$(mktemp -d)
trap 'rm -rf -- "$TEST_ROOT"' EXIT

passed=0
failed=0

assert_pass() {
    local description="$1"
    shift
    if "$@" >/dev/null 2>&1; then
        printf 'PASS: %s\n' "$description"
        ((passed += 1))
    else
        printf 'FAIL: %s\n' "$description"
        ((failed += 1))
    fi
}

assert_fail() {
    local description="$1"
    shift
    if "$@" >/dev/null 2>&1; then
        printf 'FAIL: %s\n' "$description"
        ((failed += 1))
    else
        printf 'PASS: %s\n' "$description"
        ((passed += 1))
    fi
}

assert_output_contains() {
    local description="$1"
    local expected="$2"
    shift 2
    local output
    output=$("$@" 2>&1) || true
    if [[ "$output" == *"$expected"* ]]; then
        printf 'PASS: %s\n' "$description"
        ((passed += 1))
    else
        printf 'FAIL: %s\n' "$description"
        ((failed += 1))
    fi
}

assert_file_contains() {
    local description="$1"
    local file="$2"
    local pattern="$3"
    if grep -Fq -- "$pattern" "$file"; then
        printf 'PASS: %s\n' "$description"
        ((passed += 1))
    else
        printf 'FAIL: %s\n' "$description"
        ((failed += 1))
    fi
}

# Utils used directly by row operations.
assert_fail 'String rejects empty' validate_type String ''
assert_fail 'String rejects dot' validate_type String .
assert_fail 'String rejects slash' validate_type String 'a/b'
assert_fail 'String rejects pipe' validate_type String 'a|b'
assert_pass 'String accepts valid name' validate_type String Alice
assert_pass 'Integer accepts negative value' validate_type Integer -42
assert_pass 'Integer accepts zero' validate_type Integer 0
assert_fail 'Integer rejects decimal value' validate_type Integer 4.2
assert_pass 'Float accepts integer form' validate_type Float 12
assert_pass 'Float accepts decimal form' validate_type Float -3.14
assert_pass 'Float accepts leading dot' validate_type Float .5
assert_fail 'Float rejects malformed form' validate_type Float 1.2.3
assert_pass 'Date accepts leap day' validate_type Date 2024-02-29
assert_fail 'Date rejects impossible leap day' validate_type Date 2023-02-29
assert_fail 'Date rejects normalized month' validate_type Date 2024-02-30
assert_fail 'Date rejects bad format' validate_type Date 2024/02/29
assert_fail 'Unsupported type is rejected' validate_type Boolean true

mkdir "$TEST_ROOT/db"
printf 'id|Integer|Pk\nname|String|None\nage|Integer|None\nbalance|Float|None\nborn|Date|None\n' \
    >"$TEST_ROOT/db/.people.meta"
: >"$TEST_ROOT/db/people"

values=(1 Alice 30 12.5 2024-01-01)
assert_pass 'insert valid row' insert_row "$TEST_ROOT/db" people values
assert_file_contains 'inserted row persisted' "$TEST_ROOT/db/people" '1|Alice|30|12.5|2024-01-01'

values=(2 Bob 25 0.5 2023-03-10)
assert_pass 'insert second valid row' insert_row "$TEST_ROOT/db" people values

values=(1 Carol 31 1.0 2024-01-02)
assert_fail 'duplicate primary key is rejected' insert_row "$TEST_ROOT/db" people values
values=(bad Carol 31 1.0 2024-01-02)
assert_fail 'invalid integer primary key is rejected' insert_row "$TEST_ROOT/db" people values
values=(3 Carol bad 1.0 2024-01-02)
assert_fail 'invalid integer field is rejected' insert_row "$TEST_ROOT/db" people values
values=(3 Carol 31 1.0)
assert_fail 'wrong value count is rejected' insert_row "$TEST_ROOT/db" people values
assert_fail 'nonexistent insert table is rejected' insert_row "$TEST_ROOT/db" missing values

assert_pass 'update valid field' update_row "$TEST_ROOT/db" people 1 age 31
assert_file_contains 'updated field persisted' "$TEST_ROOT/db/people" '1|Alice|31|12.5|2024-01-01'
assert_fail 'primary key update is rejected' update_row "$TEST_ROOT/db" people 1 id 99
assert_fail 'missing column update is rejected' update_row "$TEST_ROOT/db" people 1 nope 2
assert_fail 'missing primary key update is rejected' update_row "$TEST_ROOT/db" people 999 age 40
assert_fail 'invalid update type is rejected' update_row "$TEST_ROOT/db" people 1 age nope
assert_fail 'nonexistent update table is rejected' update_row "$TEST_ROOT/db" missing 1 age 2

fields=(2 3)
filters=(Alice 31)
assert_output_contains 'multiple filters match row' 'Alice' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters

fields=(1)
filters=(2)
assert_output_contains 'single filter matches second row' 'Bob' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters

fields=(1)
filters=(999)
assert_output_contains 'filter with no match reports empty result' 'no matching rows' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters

fields=(0)
filters=(Alice)
assert_fail 'column index zero is rejected' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters
fields=(99)
filters=(Alice)
assert_fail 'out-of-range column index is rejected' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters
fields=(2)
filters=(Alice extra)
assert_fail 'mismatched filter lengths are rejected' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters

fields=()
filters=()
assert_output_contains 'empty filter list uses table formatting' 'name' \
    select_by_value "$TEST_ROOT/db/.people.meta" "$TEST_ROOT/db/people" fields filters

assert_pass 'select all table' \
    select_from_table "$TEST_ROOT/db" people all fields filters
assert_fail 'select nonexistent table' \
    select_from_table "$TEST_ROOT/db" missing all fields filters

assert_pass 'delete existing row' delete_row "$TEST_ROOT/db" people 1
if grep -Fq '1|Alice|' "$TEST_ROOT/db/people"; then
    printf 'FAIL: deleted row still persisted\n'
    ((failed += 1))
else
    printf 'PASS: deleted row removed\n'
    ((passed += 1))
fi
assert_fail 'delete missing primary key' delete_row "$TEST_ROOT/db" people 999
assert_fail 'delete nonexistent table' delete_row "$TEST_ROOT/db" missing 1

assert_fail '_row_load_metadata missing file' \
    bash -c 'source "$1/lib/rows"; x=(); y=(); _row_load_metadata "$1/missing.meta" x y' _ "$ROOT_DIR"
: >"$TEST_ROOT/db/.empty.meta"
assert_fail '_row_load_metadata empty metadata' \
    bash -c 'source "$1/lib/rows"; x=(); y=(); _row_load_metadata "$2/.empty.meta" x y' _ "$ROOT_DIR" "$TEST_ROOT/db"

printf 'RESULT pass=%d fail=%d\n' "$passed" "$failed"
((failed == 0))
