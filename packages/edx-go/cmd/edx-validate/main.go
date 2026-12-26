// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Independent zero-dependency Go Reference Validator for Evidence Dependency Exchange (EDX v0.1, v0.2 & v0.3).
// Independently implements strict RFC 8259 raw JSON parsing (duplicate keys, depth limits, trailing bytes,
// lone surrogate rejection), exact RFC 8785 (JCS) canonicalization (ECMA-262 numbers + UTF-16 key order),
// ISO-8601 calendar validation, typed foundation ancestry DAG cycle detection, CiTO predicates,
// withdrawals, and partial-identification missingness bounds.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
	"unicode/utf8"
)

const (
	defaultMaxBytes         = 10 * 1024 * 1024
	defaultMaxDepth         = 32
	defaultMaxNodes         = 100000
	defaultMaxRelations     = 250000
	defaultMaxAncestryEdges = 50000
)

var coreRelations = map[string]bool{
	"SHARED_DATASET":                     true,
	"SHARED_COHORT":                      true,
	"SHARED_EXPERIMENTAL_INFRASTRUCTURE": true,
	"SHARED_ANALYTICAL_PIPELINE":         true,
	"SHARED_FUNDING":                     true,
	"SHARED_INSTITUTIONAL_LINEAGE":       true,
	"SHARED_AUTHORSHIP":                  true,
	"REUSED_METHOD_ASSUMPTION":           true,
	"REUSED_BENCHMARK":                   true,
	"SHARED_FOUNDATIONAL_REF":            true,
	"DIRECT_REPLICATION":                 true,
	"CONCEPTUAL_REPLICATION":             true,
	"INDEPENDENT_CORROBORATION":          true,
	"DERIVATIVE_EVIDENCE":                true,
	"CIRCULAR_SUPPORT":                   true,
	"RETRACTION_DEPENDENCY":              true,
	"CORRECTION_DEPENDENCY":              true,
}

var contextualRelations = map[string]bool{
	"SHARED_FUNDING":               true,
	"SHARED_INSTITUTIONAL_LINEAGE": true,
	"SHARED_AUTHORSHIP":            true,
}

var validStatuses = map[string]bool{"OBSERVED": true, "INFERRED": true, "UNRESOLVED": true}
var validCompleteness = map[string]bool{"complete": true, "partial_snapshot": true, "delta_patch": true}
var validCategories = map[string]bool{"primary_epistemic": true, "contextual_non_sufficient": true, "corroboration": true}
var validConflictTypes = map[string]bool{
	"epistemic_contradiction": true,
	"strength_divergence":     true,
	"identity_ambiguity":      true,
	"temporal_discrepancy":    true,
}
var validResStates = map[string]bool{"open_dispute": true, "superseded": true, "adjudicated": true}
var validDerivationKinds = map[string]bool{
	"item_subset":            true,
	"reannotated_subset":     true,
	"filtered_corpus":        true,
	"partial_cohort_overlap": true,
	"shared_ontology_only":   true,
	"shared_harness_only":    true,
	"derived_summary":        true,
}
var validWithdrawalTypes = map[string]bool{
	"retraction":            true,
	"expression_of_concern": true,
	"correction":            true,
	"author_withdrawal":     true,
}

var customRelRe = regexp.MustCompile(`^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$`)
var citoRe = regexp.MustCompile(`^cito:[a-zA-Z][a-zA-Z0-9_]{1,48}$`)
var semverRe = regexp.MustCompile(`^(\d+)\.(\d+)\.(\d+)$`)
var identBadRe = regexp.MustCompile(`[\s\x00-\x1f\x7f]`)
var isoDateRe = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})$`)
var rfc3339UtcRe = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z$`)

func parseSemver(s string) ([3]int, bool) {
	m := semverRe.FindStringSubmatch(s)
	if m == nil {
		return [3]int{}, false
	}
	a, _ := strconv.Atoi(m[1])
	b, _ := strconv.Atoi(m[2])
	c, _ := strconv.Atoi(m[3])
	return [3]int{a, b, c}, true
}

func isValidIdentifier(s string) bool {
	n := utf8.RuneCountInString(s)
	return n >= 1 && n <= 512 && !identBadRe.MatchString(s)
}

func isValidIsoDate(s string) bool {
	if !isoDateRe.MatchString(s) {
		return false
	}
	t, err := time.Parse("2006-01-02", s)
	return err == nil && t.Format("2006-01-02") == s
}

func isValidRfc3339Utc(s string) bool {
	m := rfc3339UtcRe.FindStringSubmatch(s)
	if m == nil {
		return false
	}
	datePart := m[1] + "-" + m[2] + "-" + m[3]
	if !isValidIsoDate(datePart) {
		return false
	}
	hh, _ := strconv.Atoi(m[4])
	mm, _ := strconv.Atoi(m[5])
	ss, _ := strconv.Atoi(m[6])
	return hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59 && ss >= 0 && ss <= 59
}

// ---------------------------------------------------------------------------
// Strict RFC 8259 Token-Stream JSON Parser (Duplicate Keys, Depth, Surrogates)
// ---------------------------------------------------------------------------

type parseErr struct {
	code string
	msg  string
}

func (e parseErr) Error() string { return e.msg }

func checkLoneSurrogateEscapes(raw []byte) error {
	// Reject unpaired \uD800-\uDFFF inside JSON string literals before Go's decoder replaces them with U+FFFD.
	n := len(raw)
	inStr := false
	for i := 0; i < n; i++ {
		c := raw[i]
		if !inStr {
			if c == '"' {
				inStr = true
			}
			continue
		}
		if c == '"' {
			inStr = false
			continue
		}
		if c == '\\' {
			i++
			if i >= n {
				return parseErr{"INVALID_JSON_SYNTAX", "unterminated escape"}
			}
			if raw[i] == 'u' {
				if i+4 >= n {
					return parseErr{"INVALID_JSON_SYNTAX", "truncated \\u escape"}
				}
				v, err := strconv.ParseUint(string(raw[i+1:i+5]), 16, 16)
				if err != nil {
					return parseErr{"INVALID_JSON_SYNTAX", "invalid hex in \\u escape"}
				}
				i += 4
				if v >= 0xD800 && v <= 0xDBFF {
					if i+6 >= n || raw[i+1] != '\\' || raw[i+2] != 'u' {
						return parseErr{"INVALID_JSON_SYNTAX", "unpaired high UTF-16 surrogate"}
					}
					low, err := strconv.ParseUint(string(raw[i+3:i+7]), 16, 16)
					if err != nil || low < 0xDC00 || low > 0xDFFF {
						return parseErr{"INVALID_JSON_SYNTAX", "unpaired high UTF-16 surrogate"}
					}
					i += 6
				} else if v >= 0xDC00 && v <= 0xDFFF {
					return parseErr{"INVALID_JSON_SYNTAX", "unpaired low UTF-16 surrogate"}
				}
			}
		}
	}
	return nil
}

func parseStrictJSONValue(dec *json.Decoder, depth int, maxDepth int) (any, error) {
	tok, err := dec.Token()
	if err != nil {
		return nil, parseErr{"INVALID_JSON_SYNTAX", "JSON parse failed: " + err.Error()}
	}
	switch d := tok.(type) {
	case json.Delim:
		if d == '{' {
			if depth+1 > maxDepth {
				return nil, parseErr{"RESOURCE_LIMIT_EXCEEDED", fmt.Sprintf("JSON nesting depth exceeds %d", maxDepth)}
			}
			obj := make(map[string]any)
			for dec.More() {
				kTok, err := dec.Token()
				if err != nil {
					return nil, parseErr{"INVALID_JSON_SYNTAX", err.Error()}
				}
				key, ok := kTok.(string)
				if !ok {
					return nil, parseErr{"INVALID_JSON_SYNTAX", "object key must be string"}
				}
				if _, exists := obj[key]; exists {
					return nil, parseErr{"DUPLICATE_JSON_KEY", fmt.Sprintf("Duplicate JSON object key: %q", key)}
				}
				val, err := parseStrictJSONValue(dec, depth+1, maxDepth)
				if err != nil {
					return nil, err
				}
				obj[key] = val
			}
			endTok, err := dec.Token()
			if err != nil || endTok != json.Delim('}') {
				return nil, parseErr{"INVALID_JSON_SYNTAX", "expected '}'"}
			}
			return obj, nil
		}
		if d == '[' {
			if depth+1 > maxDepth {
				return nil, parseErr{"RESOURCE_LIMIT_EXCEEDED", fmt.Sprintf("JSON nesting depth exceeds %d", maxDepth)}
			}
			arr := make([]any, 0)
			for dec.More() {
				val, err := parseStrictJSONValue(dec, depth+1, maxDepth)
				if err != nil {
					return nil, err
				}
				arr = append(arr, val)
			}
			endTok, err := dec.Token()
			if err != nil || endTok != json.Delim(']') {
				return nil, parseErr{"INVALID_JSON_SYNTAX", "expected ']'"}
			}
			return arr, nil
		}
		return nil, parseErr{"INVALID_JSON_SYNTAX", fmt.Sprintf("unexpected delimiter %v", d)}
	case json.Number:
		f, err := d.Float64()
		if err != nil || math.IsNaN(f) || math.IsInf(f, 0) {
			return nil, parseErr{"INVALID_JSON_SYNTAX", fmt.Sprintf("non-finite JSON number %q", d.String())}
		}
		return d, nil
	default:
		return tok, nil
	}
}

func parseStrictJSON(raw []byte, maxDepth int) (any, error) {
	if !utf8.Valid(raw) {
		return nil, parseErr{"INVALID_JSON_SYNTAX", "invalid UTF-8 encoding"}
	}
	if err := checkLoneSurrogateEscapes(raw); err != nil {
		return nil, err
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	val, err := parseStrictJSONValue(dec, 0, maxDepth)
	if err != nil {
		return nil, err
	}
	// Reject any trailing non-whitespace tokens
	if extra, err := dec.Token(); err != io.EOF {
		return nil, parseErr{"INVALID_JSON_SYNTAX", fmt.Sprintf("trailing data after root JSON value: %v", extra)}
	}
	return val, nil
}

// ---------------------------------------------------------------------------
// Strict RFC 8785 (JCS) Canonicalization (ECMA-262 Numbers + UTF-16 Key Sort)
// ---------------------------------------------------------------------------

func formatRFC8785Number(f float64) (string, error) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return "", errors.New("non-finite float")
	}
	if f == 0 {
		return "0", nil
	}
	sign := ""
	ax := f
	if f < 0 {
		sign = "-"
		ax = -f
	}
	// strconv.FormatFloat(ax, 'e', -1, 64) yields exact Ryū shortest round-trip digits.
	sci := strconv.FormatFloat(ax, 'e', -1, 64)
	eIdx := strings.IndexByte(sci, 'e')
	mant := sci[:eIdx]
	exp, _ := strconv.Atoi(sci[eIdx+1:])
	digits := strings.ReplaceAll(mant, ".", "")
	digits = strings.TrimRight(digits, "0")
	if digits == "" {
		return "0", nil
	}
	n := exp + 1
	k := len(digits)
	var body string
	switch {
	case k <= n && n <= 21:
		body = digits + strings.Repeat("0", n-k)
	case 0 < n && n <= 21:
		body = digits[:n] + "." + digits[n:]
	case -6 < n && n <= 0:
		body = "0." + strings.Repeat("0", -n) + digits
	default:
		eVal := n - 1
		eSign := ""
		if eVal >= 0 {
			eSign = "+"
		}
		if k == 1 {
			body = fmt.Sprintf("%se%s%d", digits, eSign, eVal)
		} else {
			body = fmt.Sprintf("%s.%se%s%d", digits[:1], digits[1:], eSign, eVal)
		}
	}
	return sign + body, nil
}

func escapeRFC8785String(s string, buf *bytes.Buffer) {
	buf.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			buf.WriteString(`\"`)
		case '\\':
			buf.WriteString(`\\`)
		case '\b':
			buf.WriteString(`\b`)
		case '\f':
			buf.WriteString(`\f`)
		case '\n':
			buf.WriteString(`\n`)
		case '\r':
			buf.WriteString(`\r`)
		case '\t':
			buf.WriteString(`\t`)
		default:
			if r < 0x20 {
				buf.WriteString(fmt.Sprintf(`\u%04x`, r))
			} else {
				buf.WriteRune(r)
			}
		}
	}
	buf.WriteByte('"')
}

func lessUTF16(a, b string) bool {
	ua := utf16.Encode([]rune(a))
	ub := utf16.Encode([]rune(b))
	minLen := len(ua)
	if len(ub) < minLen {
		minLen = len(ub)
	}
	for i := 0; i < minLen; i++ {
		if ua[i] != ub[i] {
			return ua[i] < ub[i]
		}
	}
	return len(ua) < len(ub)
}

func canonicalizeRFC8785(v any, buf *bytes.Buffer) error {
	switch x := v.(type) {
	case nil:
		buf.WriteString("null")
	case bool:
		if x {
			buf.WriteString("true")
		} else {
			buf.WriteString("false")
		}
	case json.Number:
		f, err := x.Float64()
		if err != nil {
			return err
		}
		s, err := formatRFC8785Number(f)
		if err != nil {
			return err
		}
		buf.WriteString(s)
	case float64:
		s, err := formatRFC8785Number(x)
		if err != nil {
			return err
		}
		buf.WriteString(s)
	case string:
		escapeRFC8785String(x, buf)
	case []any:
		buf.WriteByte('[')
		for i, item := range x {
			if i > 0 {
				buf.WriteByte(',')
			}
			if err := canonicalizeRFC8785(item, buf); err != nil {
				return err
			}
		}
		buf.WriteByte(']')
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Slice(keys, func(i, j int) bool { return lessUTF16(keys[i], keys[j]) })
		buf.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				buf.WriteByte(',')
			}
			escapeRFC8785String(k, buf)
			buf.WriteByte(':')
			if err := canonicalizeRFC8785(x[k], buf); err != nil {
				return err
			}
		}
		buf.WriteByte('}')
	default:
		return fmt.Errorf("unsupported type %T", v)
	}
	return nil
}

func asFiniteFloat(v any) (float64, bool) {
	switch x := v.(type) {
	case json.Number:
		f, err := x.Float64()
		if err != nil || math.IsNaN(f) || math.IsInf(f, 0) {
			return 0, false
		}
		return f, true
	case float64:
		if math.IsNaN(x) || math.IsInf(x, 0) {
			return 0, false
		}
		return x, true
	default:
		return 0, false
	}
}

func asExactInt(v any) (int64, bool) {
	switch x := v.(type) {
	case json.Number:
		s := x.String()
		if strings.ContainsAny(s, ".eE") {
			return 0, false
		}
		if i, err := x.Int64(); err == nil && i >= -9007199254740992 && i <= 9007199254740992 {
			return i, true
		}
		return 0, false
	default:
		return 0, false
	}
}

func detectAncestryCycle(edges [][2]string) bool {
	adj := map[string][]string{}
	nodes := map[string]bool{}
	for _, e := range edges {
		if e[0] == e[1] {
			return true
		}
		adj[e[0]] = append(adj[e[0]], e[1])
		nodes[e[0]] = true
		nodes[e[1]] = true
	}
	color := map[string]int{}
	type frame struct {
		u   string
		idx int
	}
	for start := range nodes {
		if color[start] != 0 {
			continue
		}
		stack := []frame{{u: start, idx: 0}}
		color[start] = 1
		for len(stack) > 0 {
			top := &stack[len(stack)-1]
			nbrs := adj[top.u]
			if top.idx < len(nbrs) {
				v := nbrs[top.idx]
				top.idx++
				if color[v] == 1 {
					return true
				}
				if color[v] == 0 {
					color[v] = 1
					stack = append(stack, frame{u: v, idx: 0})
				}
			} else {
				color[top.u] = 2
				stack = stack[:len(stack)-1]
			}
		}
	}
	return false
}

type ValidationResult struct {
	OK                 bool     `json:"ok"`
	EdxVersion         string   `json:"edx_version,omitempty"`
	ContentShaVerified bool     `json:"content_sha256_verified"`
	ComputedSha256     string   `json:"computed_sha256,omitempty"`
	EvidenceCount      int      `json:"evidence_count"`
	FoundationCount    int      `json:"foundation_count"`
	RelationCount      int      `json:"relation_count"`
	AncestryEdgeCount  int      `json:"ancestry_edge_count"`
	ConflictCount      int      `json:"conflict_count"`
	WithdrawalCount    int      `json:"withdrawal_count"`
	CustomVocabCount   int      `json:"custom_vocab_count"`
	ErrorCodes         []string `json:"error_codes"`
	Errors             []string `json:"errors"`
}

func validate(raw []byte) ValidationResult {
	res := ValidationResult{ErrorCodes: []string{}, Errors: []string{}}
	codeSet := map[string]bool{}
	fail := func(code, msg string) {
		codeSet[code] = true
		res.Errors = append(res.Errors, fmt.Sprintf("[%s] %s", code, msg))
	}
	finalize := func() ValidationResult {
		for c := range codeSet {
			res.ErrorCodes = append(res.ErrorCodes, c)
		}
		sort.Strings(res.ErrorCodes)
		res.OK = len(res.Errors) == 0
		return res
	}

	if len(raw) > defaultMaxBytes {
		fail("RESOURCE_LIMIT_EXCEEDED", fmt.Sprintf("Payload size %d exceeds limit %d", len(raw), defaultMaxBytes))
		return finalize()
	}

	parsed, err := parseStrictJSON(raw, defaultMaxDepth)
	if err != nil {
		if pe, ok := err.(parseErr); ok {
			fail(pe.code, pe.msg)
		} else {
			fail("INVALID_JSON_SYNTAX", err.Error())
		}
		return finalize()
	}

	doc, ok := parsed.(map[string]any)
	if !ok {
		fail("INVALID_ROOT", "Root document must be a JSON object")
		return finalize()
	}

	verStr, _ := doc["edx_version"].(string)
	res.EdxVersion = verStr
	ver, verOk := parseSemver(verStr)
	isV01 := verOk && ver[0] == 0 && ver[1] == 1
	isV02 := verOk && ver[0] == 0 && ver[1] == 2
	isV03 := verOk && ver[0] == 0 && ver[1] == 3
	isV02Plus := isV02 || isV03
	if !isV01 && !isV02 && !isV03 {
		fail("UNSUPPORTED_VERSION", fmt.Sprintf("Unsupported edx_version %q", verStr))
	}

	_, hasMinR := doc["min_compatible_reader"]
	if isV02Plus || hasMinR {
		mrStr, _ := doc["min_compatible_reader"].(string)
		mr, mrOk := parseSemver(mrStr)
		if !mrOk {
			fail("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader")
		} else if mr[0] > 0 || (mr[0] == 0 && mr[1] > 3) || (mr[0] == 0 && mr[1] == 3 && mr[2] > 999) || (verOk && (mr[0] > ver[0] || (mr[0] == ver[0] && mr[1] > ver[1]) || (mr[0] == ver[0] && mr[1] == ver[1] && mr[2] > ver[2]))) {
			fail("UNSUPPORTED_VERSION", fmt.Sprintf("min_compatible_reader %q exceeds 0.3.x or bundle edx_version %q", mrStr, verStr))
		}
	}

	req := []string{"edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"}
	if isV02Plus {
		req = append(req, "min_compatible_reader", "graph_completeness", "epistemic_contract")
	}
	for _, f := range req {
		v, exists := doc[f]
		if !exists || v == nil {
			fail("MISSING_REQUIRED_FIELD", "Missing required field: "+f)
		}
	}

	if idRaw, exists := doc["id"]; exists && idRaw != nil {
		idStr, ok := idRaw.(string)
		if !ok || idStr == "" {
			fail("MISSING_REQUIRED_FIELD", "id must be a non-empty string")
		} else if !isValidIdentifier(idStr) {
			fail("INVALID_IDENTIFIER", fmt.Sprintf("Invalid root id: %q", idStr))
		}
	}
	if caRaw, exists := doc["created_at"]; exists && caRaw != nil {
		caStr, ok := caRaw.(string)
		if !ok || !isValidRfc3339Utc(caStr) {
			fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("Invalid created_at: %v", caRaw))
		}
	}

	if isV02Plus {
		gc, _ := doc["graph_completeness"].(string)
		if !validCompleteness[gc] {
			fail("INVALID_COMPLETENESS", fmt.Sprintf("Invalid graph_completeness: %q", gc))
		}
	}

	rawEv, evIsArr := doc["evidence_items"].([]any)
	rawFn, fnIsArr := doc["foundations"].([]any)
	rawRel, relIsArr := doc["relations"].([]any)
	if doc["evidence_items"] != nil && !evIsArr {
		fail("MISSING_REQUIRED_FIELD", "evidence_items must be an array")
	}
	if doc["foundations"] != nil && !fnIsArr {
		fail("MISSING_REQUIRED_FIELD", "foundations must be an array")
	}
	if doc["relations"] != nil && !relIsArr {
		fail("MISSING_REQUIRED_FIELD", "relations must be an array")
	}
	if len(rawEv)+len(rawFn) > defaultMaxNodes {
		fail("RESOURCE_LIMIT_EXCEEDED", "Node count exceeds limit")
	}
	if len(rawRel) > defaultMaxRelations {
		fail("RESOURCE_LIMIT_EXCEEDED", "Relation count exceeds limit")
	}
	if rawAncArr, ok := doc["ancestry_edges"].([]any); ok && len(rawAncArr) > defaultMaxAncestryEdges {
		fail("RESOURCE_LIMIT_EXCEEDED", "Ancestry edge count exceeds limit")
	}

	if cRaw, exists := doc["epistemic_contract"]; isV02Plus || (exists && cRaw != nil) {
		cMap, ok := cRaw.(map[string]any)
		if !ok {
			fail("INVALID_CONTRACT", "epistemic_contract must be an object")
		} else {
			if b, ok := cMap["contextual_ties_non_sufficient"].(bool); !ok || !b {
				fail("INVALID_CONTRACT", "contextual_ties_non_sufficient must be true")
			}
			if b, ok := cMap["is_misconduct_determination"].(bool); !ok || b {
				fail("INVALID_CONTRACT", "is_misconduct_determination must be false")
			}
			if b, ok := cMap["dependency_equated_with_invalidity"].(bool); !ok || b {
				fail("INVALID_CONTRACT", "dependency_equated_with_invalidity must be false")
			}
			if isV02Plus {
				if b, ok := cMap["is_universal_truth_score"].(bool); !ok || b {
					fail("INVALID_CONTRACT", "is_universal_truth_score must be false")
				}
			}
		}
	}

	customVocab := map[string]string{}
	if rawVocabVal, exists := doc["custom_relation_vocabularies"]; exists && rawVocabVal != nil {
		rawVocab, ok := rawVocabVal.([]any)
		if !ok {
			fail("INVALID_CUSTOM_VOCAB", "custom_relation_vocabularies must be an array")
		} else {
			for i, item := range rawVocab {
				cv, ok := item.(map[string]any)
				if !ok {
					fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("custom_relation_vocabularies[%d] must be object", i))
					continue
				}
				rt, _ := cv["relation_type"].(string)
				cat, _ := cv["epistemic_category"].(string)
				uri, _ := cv["definition_uri"].(string)
				if !customRelRe.MatchString(rt) {
					fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("Invalid custom relation_type %q", rt))
				}
				if coreRelations[rt] {
					fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("Cannot override core relation_type %q", rt))
				}
				if !validCategories[cat] {
					fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("Invalid epistemic_category %q", cat))
				}
				if uri == "" {
					fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("Missing definition_uri for %q", rt))
				}
				customVocab[rt] = cat
			}
		}
	}
	res.CustomVocabCount = len(customVocab)

	evIds := map[string]bool{}
	for i, item := range rawEv {
		m, ok := item.(map[string]any)
		eid, has := "", false
		if ok {
			eid, has = m["evidence_id"].(string)
		}
		if !ok || !has || eid == "" {
			fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("evidence_items[%d].evidence_id must be non-empty string", i))
			continue
		}
		if !isValidIdentifier(eid) {
			fail("INVALID_IDENTIFIER", fmt.Sprintf("Invalid evidence_id: %q", eid))
		}
		if evIds[eid] {
			fail("DUPLICATE_ID", "Duplicate evidence_id: "+eid)
		}
		evIds[eid] = true
		if pd, exists := m["pub_date"]; exists && pd != nil {
			if pdStr, ok := pd.(string); !ok || !isValidIsoDate(pdStr) {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("evidence_items[%d].pub_date invalid ISO date", i))
			}
		}
		if py, exists := m["pub_year"]; exists && py != nil {
			if _, ok := asExactInt(py); !ok {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("evidence_items[%d].pub_year must be exact safe integer", i))
			}
		}
	}
	res.EvidenceCount = len(evIds)

	fnIds := map[string]bool{}
	pfidPairs := make([][2]string, 0)
	for i, item := range rawFn {
		m, ok := item.(map[string]any)
		fid, has := "", false
		if ok {
			fid, has = m["foundation_id"].(string)
		}
		if !ok || !has || fid == "" {
			fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("foundations[%d].foundation_id must be non-empty string", i))
			continue
		}
		if !isValidIdentifier(fid) {
			fail("INVALID_IDENTIFIER", fmt.Sprintf("Invalid foundation_id: %q", fid))
		}
		if fnIds[fid] {
			fail("DUPLICATE_ID", "Duplicate foundation_id: "+fid)
		}
		fnIds[fid] = true
		if pf, ok := m["parent_foundation_id"].(string); ok && pf != "" {
			pfidPairs = append(pfidPairs, [2]string{fid, pf})
		}
	}
	res.FoundationCount = len(fnIds)

	if isV03 {
		for id := range evIds {
			if fnIds[id] {
				fail("NODE_NAMESPACE_COLLISION", fmt.Sprintf("ID %q appears in both evidence_items and foundations", id))
			}
		}
	}

	known := map[string]bool{}
	for k := range evIds {
		known[k] = true
	}
	for k := range fnIds {
		known[k] = true
	}

	relIds := map[string]bool{}
	res.RelationCount = len(rawRel)
	for i, item := range rawRel {
		rel, ok := item.(map[string]any)
		if !ok {
			fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("relations[%d] must be object", i))
			continue
		}
		if ridRaw, exists := rel["relation_id"]; exists && ridRaw != nil {
			rid, ok := ridRaw.(string)
			if !ok || rid == "" {
				fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("relations[%d].relation_id must be non-empty string", i))
			} else if !isValidIdentifier(rid) {
				fail("INVALID_IDENTIFIER", fmt.Sprintf("relations[%d].relation_id invalid", i))
			} else if relIds[rid] {
				fail("DUPLICATE_ID", "Duplicate relation_id: "+rid)
			} else {
				relIds[rid] = true
			}
		}
		rt, _ := rel["relation_type"].(string)
		_, isCustom := customVocab[rt]
		if !coreRelations[rt] && !isCustom {
			fail("INVALID_RELATION_TYPE", fmt.Sprintf("relations[%d].relation_type invalid: %q", i, rt))
		}
		if contextualRelations[rt] || customVocab[rt] == "contextual_non_sufficient" {
			pFlag, pOk := rel["is_primary_epistemic"].(bool)
			catStr, _ := rel["epistemic_category"].(string)
			if (pOk && pFlag) || catStr == "primary_epistemic" {
				fail("INVALID_CONTRACT", fmt.Sprintf("relations[%d] contextual relation %q cannot be primary", i, rt))
			}
		}
		if citoRaw, exists := rel["cito_predicate"]; exists && citoRaw != nil {
			if citoStr, ok := citoRaw.(string); !ok || !citoRe.MatchString(citoStr) {
				fail("INVALID_CITO_PREDICATE", fmt.Sprintf("relations[%d].cito_predicate invalid", i))
			}
		}
		st, _ := rel["epistemic_status"].(string)
		if !validStatuses[st] {
			fail("INVALID_EPISTEMIC_STATUS", fmt.Sprintf("relations[%d].epistemic_status invalid: %q", i, st))
		}
		for _, fld := range []string{"dependency_strength", "uncertainty"} {
			fv, ok := asFiniteFloat(rel[fld])
			if !ok || fv < 0 || fv > 1 {
				fail("INVALID_RANGE", fmt.Sprintf("relations[%d].%s must be in [0, 1]", i, fld))
			}
		}
		if ciRaw, exists := rel["confidence_interval"]; exists && ciRaw != nil {
			ci, ok := ciRaw.([]any)
			if !ok || len(ci) != 2 {
				fail("INVALID_RANGE", fmt.Sprintf("relations[%d].confidence_interval must be [lo, hi]", i))
			} else {
				lo, ok1 := asFiniteFloat(ci[0])
				hi, ok2 := asFiniteFloat(ci[1])
				if !ok1 || !ok2 || lo < 0 || hi > 1 || lo > hi {
					fail("INVALID_RANGE", fmt.Sprintf("relations[%d].confidence_interval out of bounds", i))
				}
			}
		}
		src, _ := rel["source_id"].(string)
		tgt, _ := rel["target_id"].(string)
		if !known[src] {
			fail("DANGLING_REFERENCE", fmt.Sprintf("relations[%d].source_id %q not found", i, src))
		}
		if !known[tgt] {
			fail("DANGLING_REFERENCE", fmt.Sprintf("relations[%d].target_id %q not found", i, tgt))
		}
		vfRaw, hasVf := rel["valid_from"]
		vtRaw, hasVt := rel["valid_to"]
		dyRaw, hasDy := rel["disclosed_year"]
		vf, vfOk := int64(0), false
		vt, vtOk := int64(0), false
		if hasVf && vfRaw != nil {
			vf, vfOk = asExactInt(vfRaw)
			if !vfOk {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].valid_from must be exact integer", i))
			}
		}
		if hasVt && vtRaw != nil {
			vt, vtOk = asExactInt(vtRaw)
			if !vtOk {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].valid_to must be exact integer", i))
			}
		}
		if hasDy && dyRaw != nil {
			if _, ok := asExactInt(dyRaw); !ok {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].disclosed_year must be exact integer", i))
			}
		}
		if vfOk && vtOk && vf > vt {
			fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d] valid_from > valid_to", i))
		}
		vfd, vfdOk := "", false
		vtd, vtdOk := "", false
		if raw, exists := rel["valid_from_date"]; exists && raw != nil {
			s, ok := raw.(string)
			if !ok || !isValidIsoDate(s) {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].valid_from_date invalid ISO date", i))
			} else {
				vfd, vfdOk = s, true
			}
		}
		if raw, exists := rel["valid_to_date"]; exists && raw != nil {
			s, ok := raw.(string)
			if !ok || !isValidIsoDate(s) {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].valid_to_date invalid ISO date", i))
			} else {
				vtd, vtdOk = s, true
			}
		}
		if raw, exists := rel["disclosed_at"]; exists && raw != nil {
			if s, ok := raw.(string); !ok || !isValidIsoDate(s) {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].disclosed_at invalid ISO date", i))
			}
		}
		if vfdOk && vtdOk && vfd > vtd {
			fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d] valid_from_date > valid_to_date", i))
		}
		if raw, exists := rel["observed_at"]; exists && raw != nil {
			if s, ok := raw.(string); !ok || !isValidRfc3339Utc(s) {
				fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d].observed_at invalid RFC 3339 UTC", i))
			}
		}
	}

	// Foundation ancestry DAG validation (ancestry_edges[] + foundations[].parent_foundation_id)
	pairs := make([][2]string, 0, len(pfidPairs))
	for _, pp := range pfidPairs {
		if fnIds[pp[0]] && fnIds[pp[1]] {
			pairs = append(pairs, pp)
		}
	}
	if rawAnc, exists := doc["ancestry_edges"]; exists && rawAnc != nil {
		ancArr, ok := rawAnc.([]any)
		if !ok {
			fail("INVALID_ANCESTRY_EDGE", "ancestry_edges must be an array")
		} else {
			res.AncestryEdgeCount = len(ancArr)
			edgeIds := map[string]bool{}
			for i, item := range ancArr {
				ae, ok := item.(map[string]any)
				if !ok {
					fail("INVALID_ANCESTRY_EDGE", fmt.Sprintf("ancestry_edges[%d] must be object", i))
					continue
				}
				if eidRaw, exists := ae["edge_id"]; exists && eidRaw != nil {
					eid, ok := eidRaw.(string)
					if !ok || !isValidIdentifier(eid) {
						fail("INVALID_IDENTIFIER", fmt.Sprintf("ancestry_edges[%d].edge_id invalid", i))
					} else if edgeIds[eid] {
						fail("DUPLICATE_ID", "Duplicate ancestry edge_id: "+eid)
					} else {
						edgeIds[eid] = true
					}
				}
				cid, _ := ae["child_foundation_id"].(string)
				pid, _ := ae["parent_foundation_id"].(string)
				if !fnIds[cid] {
					fail("DANGLING_REFERENCE", fmt.Sprintf("ancestry_edges[%d].child_foundation_id not found", i))
				}
				if !fnIds[pid] {
					fail("DANGLING_REFERENCE", fmt.Sprintf("ancestry_edges[%d].parent_foundation_id not found", i))
				}
				dk, _ := ae["derivation_kind"].(string)
				if !validDerivationKinds[dk] {
					fail("INVALID_ANCESTRY_EDGE", fmt.Sprintf("ancestry_edges[%d].derivation_kind invalid", i))
				}
				ow, okOw := asFiniteFloat(ae["overlap_weight"])
				if !okOw || ow < 0 || ow > 1 {
					fail("INVALID_ANCESTRY_EDGE", fmt.Sprintf("ancestry_edges[%d].overlap_weight must be in [0, 1]", i))
				}
				if rawObs, exists := ae["observed_at"]; exists && rawObs != nil {
					if s, ok := rawObs.(string); !ok || !isValidRfc3339Utc(s) {
						fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("ancestry_edges[%d].observed_at invalid RFC 3339 UTC", i))
					}
				}
				if fnIds[cid] && fnIds[pid] {
					pairs = append(pairs, [2]string{cid, pid})
				}
			}
		}
	}
	if len(pairs) > 0 && detectAncestryCycle(pairs) {
		fail("CYCLIC_ANCESTRY", "Directed cycle detected in foundation ancestry DAG")
	}

	// Conflicts validation (strict array check + >= 2 distinct relation_ids!)
	if rawConfVal, exists := doc["conflicts"]; exists && rawConfVal != nil {
		rawConf, ok := rawConfVal.([]any)
		if !ok {
			fail("INVALID_CONFLICT", "conflicts must be an array")
		} else {
			res.ConflictCount = len(rawConf)
			for i, item := range rawConf {
				c, ok := item.(map[string]any)
				if !ok {
					fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d] must be object", i))
					continue
				}
				rids, ok := c["relation_ids"].([]any)
				uniqRids := map[string]bool{}
				if ok {
					for _, r := range rids {
						if rs, isS := r.(string); isS {
							uniqRids[rs] = true
						}
					}
				}
				if !ok || len(rids) < 2 || len(uniqRids) < 2 {
					fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].relation_ids must have >= 2 distinct entries", i))
				} else {
					for _, r := range rids {
						rs, _ := r.(string)
						if !relIds[rs] {
							fail("DANGLING_REFERENCE", fmt.Sprintf("conflicts[%d] unknown relation_id %q", i, rs))
						}
					}
				}
				ct, _ := c["conflict_type"].(string)
				rs, _ := c["resolution_state"].(string)
				if !validConflictTypes[ct] {
					fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].conflict_type invalid", i))
				}
				if !validResStates[rs] {
					fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].resolution_state invalid", i))
				}
			}
		}
	}

	// Withdrawals validation
	if rawWd, exists := doc["withdrawals"]; exists && rawWd != nil {
		wdArr, ok := rawWd.([]any)
		if !ok {
			fail("INVALID_WITHDRAWAL", "withdrawals must be an array")
		} else {
			res.WithdrawalCount = len(wdArr)
			for i, item := range wdArr {
				wd, ok := item.(map[string]any)
				if !ok {
					fail("INVALID_WITHDRAWAL", fmt.Sprintf("withdrawals[%d] must be object", i))
					continue
				}
				tid, _ := wd["target_id"].(string)
				if !known[tid] {
					fail("DANGLING_REFERENCE", fmt.Sprintf("withdrawals[%d].target_id not found", i))
				}
				nt, _ := wd["notice_type"].(string)
				if !validWithdrawalTypes[nt] {
					fail("INVALID_WITHDRAWAL", fmt.Sprintf("withdrawals[%d].notice_type invalid", i))
				}
				da, _ := wd["disclosed_at"].(string)
				if !isValidIsoDate(da) {
					fail("INVALID_WITHDRAWAL", fmt.Sprintf("withdrawals[%d].disclosed_at invalid YYYY-MM-DD", i))
				}
			}
		}
	}

	// Missingness bounds validation
	if mbRaw, exists := doc["missingness_bounds"]; exists && mbRaw != nil {
		mb, ok := mbRaw.(map[string]any)
		if !ok {
			fail("INVALID_MISSINGNESS_BOUNDS", "missingness_bounds must be an object")
		} else {
			if uecRaw, exists := mb["unresolved_evidence_count"]; exists && uecRaw != nil {
				uec, ok := asExactInt(uecRaw)
				if !ok || uec < 0 {
					fail("INVALID_MISSINGNESS_BOUNDS", "unresolved_evidence_count must be integer >= 0")
				}
			}
			for _, uf := range []string{"unobserved_edge_rate_upper", "mnar_delta"} {
				if vRaw, exists := mb[uf]; exists && vRaw != nil {
					fv, ok := asFiniteFloat(vRaw)
					if !ok || fv < 0 || fv > 1 {
						fail("INVALID_MISSINGNESS_BOUNDS", "missingness_bounds."+uf+" must be in [0, 1]")
					}
				}
			}
			if ediRaw, exists := mb["effective_diversity_interval"]; exists && ediRaw != nil {
				edi, ok := ediRaw.([]any)
				if !ok || len(edi) != 2 {
					fail("INVALID_MISSINGNESS_BOUNDS", "effective_diversity_interval must be [lo, hi]")
				} else {
					lo, ok1 := asFiniteFloat(edi[0])
					hi, ok2 := asFiniteFloat(edi[1])
					if !ok1 || !ok2 || lo < 0 || lo > hi {
						fail("INVALID_MISSINGNESS_BOUNDS", "effective_diversity_interval invalid bounds")
					}
				}
			}
		}
	}

	// Integrity SHA-256 (RFC 8785 JCS)
	core := make(map[string]any, len(doc))
	for k, v := range doc {
		if k != "integrity" {
			core[k] = v
		}
	}
	var cbuf bytes.Buffer
	if err := canonicalizeRFC8785(core, &cbuf); err != nil {
		fail("INTEGRITY_MISMATCH", "Canonicalization failed: "+err.Error())
	} else {
		sum := sha256.Sum256(cbuf.Bytes())
		res.ComputedSha256 = hex.EncodeToString(sum[:])
		expectedSha := ""
		if integ, ok := doc["integrity"].(map[string]any); ok {
			if isV03 {
				if cn, _ := integ["canonicalization"].(string); cn != "rfc8785-jcs" {
					fail("INTEGRITY_MISMATCH", "EDX v0.3 requires integrity.canonicalization == 'rfc8785-jcs'")
				}
			}
			expectedSha, _ = integ["content_sha256"].(string)
		}
		res.ContentShaVerified = expectedSha != "" && expectedSha == res.ComputedSha256
		if !res.ContentShaVerified {
			fail("INTEGRITY_MISMATCH", fmt.Sprintf("content_sha256 mismatch: expected %q, computed %q", expectedSha, res.ComputedSha256))
		}
	}

	return finalize()
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "Usage: edx-validate <bundle.edx.json>")
		os.Exit(2)
	}
	raw, err := os.ReadFile(os.Args[1])
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error reading %s: %v\n", os.Args[1], err)
		os.Exit(2)
	}
	res := validate(raw)
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	enc.SetEscapeHTML(false)
	_ = enc.Encode(res)
	if !res.OK {
		os.Exit(1)
	}
}
