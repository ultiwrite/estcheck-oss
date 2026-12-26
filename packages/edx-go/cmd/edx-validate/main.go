// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Independent zero-dependency Go Reference Validator for Evidence Dependency Exchange (EDX v0.1 & v0.2).
// Independently implements edx-jcs-v1 canonicalization, SHA-256 verification, version negotiation,
// custom relation vocabularies, contextual non-conflation, and conflict reconciliation.
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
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
var customRelRe = regexp.MustCompile(`^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$`)
var semverRe = regexp.MustCompile(`^(\d+)\.(\d+)\.(\d+)$`)

func parseSemver(s string) ([3]int, bool) {
	m := semverRe.FindStringSubmatch(strings.TrimSpace(s))
	if m == nil {
		return [3]int{}, false
	}
	a, _ := strconv.Atoi(m[1])
	b, _ := strconv.Atoi(m[2])
	c, _ := strconv.Atoi(m[3])
	return [3]int{a, b, c}, true
}

func jsonEscapeString(s string) string {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(s)
	out := buf.String()
	return strings.TrimSuffix(out, "\n")
}

func canonicalizeJcs(v any, buf *bytes.Buffer) error {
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
		if err != nil || math.IsNaN(f) || math.IsInf(f, 0) {
			return fmt.Errorf("non-finite number %q", x.String())
		}
		if f == 0 {
			buf.WriteString("0")
		} else if math.Trunc(f) == f && math.Abs(f) < 9007199254740992 {
			buf.WriteString(strconv.FormatInt(int64(f), 10))
		} else {
			buf.WriteString(strconv.FormatFloat(f, 'g', -1, 64))
		}
	case float64:
		if math.IsNaN(x) || math.IsInf(x, 0) {
			return fmt.Errorf("non-finite float")
		}
		if x == 0 {
			buf.WriteString("0")
		} else if math.Trunc(x) == x && math.Abs(x) < 9007199254740992 {
			buf.WriteString(strconv.FormatInt(int64(x), 10))
		} else {
			buf.WriteString(strconv.FormatFloat(x, 'g', -1, 64))
		}
	case string:
		buf.WriteString(jsonEscapeString(x))
	case []any:
		buf.WriteByte('[')
		for i, item := range x {
			if i > 0 {
				buf.WriteByte(',')
			}
			if err := canonicalizeJcs(item, buf); err != nil {
				return err
			}
		}
		buf.WriteByte(']')
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		buf.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				buf.WriteByte(',')
			}
			buf.WriteString(jsonEscapeString(k))
			buf.WriteByte(':')
			if err := canonicalizeJcs(x[k], buf); err != nil {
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
		if i, err := x.Int64(); err == nil {
			return i, true
		}
		return 0, false
	default:
		return 0, false
	}
}

type ValidationResult struct {
	OK                 bool     `json:"ok"`
	EdxVersion         string   `json:"edx_version,omitempty"`
	ContentShaVerified bool     `json:"content_sha256_verified"`
	ComputedSha256     string   `json:"computed_sha256,omitempty"`
	EvidenceCount      int      `json:"evidence_count"`
	FoundationCount    int      `json:"foundation_count"`
	RelationCount      int      `json:"relation_count"`
	ConflictCount      int      `json:"conflict_count"`
	CustomVocabCount   int      `json:"custom_vocab_count"`
	ErrorCodes         []string `json:"error_codes"`
	Errors             []string `json:"errors"`
}

func validate(raw []byte) ValidationResult {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var parsed any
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

	if err := dec.Decode(&parsed); err != nil {
		fail("INVALID_ROOT", "JSON parse failed: "+err.Error())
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
	if !isV01 && !isV02 {
		fail("UNSUPPORTED_VERSION", fmt.Sprintf("Unsupported edx_version %q", verStr))
	}

	_, hasMinR := doc["min_compatible_reader"]
	if isV02 || hasMinR {
		mrStr, _ := doc["min_compatible_reader"].(string)
		mr, mrOk := parseSemver(mrStr)
		if !mrOk {
			fail("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader")
		} else if mr[0] > 0 || (mr[0] == 0 && mr[1] > 2) {
			fail("UNSUPPORTED_VERSION", fmt.Sprintf("min_compatible_reader %q exceeds 0.2.x", mrStr))
		}
	}

	req := []string{"edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"}
	if isV02 {
		req = append(req, "min_compatible_reader", "graph_completeness", "epistemic_contract")
	}
	for _, f := range req {
		v, exists := doc[f]
		if !exists || v == nil {
			fail("MISSING_REQUIRED_FIELD", "Missing required field: "+f)
		}
	}

	if isV02 {
		gc, _ := doc["graph_completeness"].(string)
		if !validCompleteness[gc] {
			fail("INVALID_COMPLETENESS", fmt.Sprintf("Invalid graph_completeness %q", gc))
		}
	}

	if cRaw, hasC := doc["epistemic_contract"]; isV02 || hasC {
		contract, ok := cRaw.(map[string]any)
		if !ok {
			fail("INVALID_CONTRACT", "epistemic_contract must be an object")
		} else {
			if b, ok := contract["contextual_ties_non_sufficient"].(bool); !ok || !b {
				fail("INVALID_CONTRACT", "contextual_ties_non_sufficient must be true")
			}
			if b, ok := contract["is_misconduct_determination"].(bool); !ok || b {
				fail("INVALID_CONTRACT", "is_misconduct_determination must be false")
			}
			if b, ok := contract["dependency_equated_with_invalidity"].(bool); !ok || b {
				fail("INVALID_CONTRACT", "dependency_equated_with_invalidity must be false")
			}
			if isV02 {
				if b, ok := contract["is_universal_truth_score"].(bool); !ok || b {
					fail("INVALID_CONTRACT", "is_universal_truth_score must be false")
				}
			}
		}
	}

	customVocab := map[string]string{}
	if cvList, ok := doc["custom_relation_vocabularies"].([]any); ok {
		for i, item := range cvList {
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
				fail("INVALID_CUSTOM_VOCAB", fmt.Sprintf("Cannot override core relation %q", rt))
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
	res.CustomVocabCount = len(customVocab)

	evIds := map[string]bool{}
	if evList, ok := doc["evidence_items"].([]any); ok {
		for i, item := range evList {
			m, ok := item.(map[string]any)
			id, idOk := m["evidence_id"].(string)
			if !ok || !idOk || id == "" {
				fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("evidence_items[%d].evidence_id invalid", i))
				continue
			}
			if evIds[id] {
				fail("DUPLICATE_ID", fmt.Sprintf("Duplicate evidence_id %q", id))
			}
			evIds[id] = true
		}
	}
	res.EvidenceCount = len(evIds)

	fnIds := map[string]bool{}
	if fnList, ok := doc["foundations"].([]any); ok {
		for i, item := range fnList {
			m, ok := item.(map[string]any)
			id, idOk := m["foundation_id"].(string)
			if !ok || !idOk || id == "" {
				fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("foundations[%d].foundation_id invalid", i))
				continue
			}
			if fnIds[id] {
				fail("DUPLICATE_ID", fmt.Sprintf("Duplicate foundation_id %q", id))
			}
			fnIds[id] = true
		}
	}
	res.FoundationCount = len(fnIds)

	relIds := map[string]bool{}
	if relList, ok := doc["relations"].([]any); ok {
		res.RelationCount = len(relList)
		for i, item := range relList {
			rel, ok := item.(map[string]any)
			if !ok {
				fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("relations[%d] must be object", i))
				continue
			}
			if ridRaw, hasRid := rel["relation_id"]; hasRid && ridRaw != nil {
				rid, ok := ridRaw.(string)
				if !ok || rid == "" {
					fail("MISSING_REQUIRED_FIELD", fmt.Sprintf("relations[%d].relation_id invalid", i))
				} else if relIds[rid] {
					fail("DUPLICATE_ID", fmt.Sprintf("Duplicate relation_id %q", rid))
				} else {
					relIds[rid] = true
				}
			}
			rt, _ := rel["relation_type"].(string)
			_, isCustom := customVocab[rt]
			if !coreRelations[rt] && !isCustom {
				fail("INVALID_RELATION_TYPE", fmt.Sprintf("relations[%d].relation_type invalid: %q", i, rt))
			}
			if contextualRelations[rt] {
				if isPrim, ok := rel["is_primary_epistemic"].(bool); ok && isPrim {
					fail("INVALID_CONTRACT", fmt.Sprintf("relations[%d] contextual relation marked primary", i))
				}
			}
			st, _ := rel["epistemic_status"].(string)
			if !validStatuses[st] {
				fail("INVALID_EPISTEMIC_STATUS", fmt.Sprintf("relations[%d].epistemic_status invalid", i))
			}
			for _, fld := range []string{"dependency_strength", "uncertainty"} {
				fv, ok := asFiniteFloat(rel[fld])
				if !ok || fv < 0 || fv > 1 {
					fail("INVALID_RANGE", fmt.Sprintf("relations[%d].%s out of [0,1]", i, fld))
				}
			}
			if ciRaw, hasCi := rel["confidence_interval"]; hasCi && ciRaw != nil {
				ciArr, ok := ciRaw.([]any)
				if !ok || len(ciArr) != 2 {
					fail("INVALID_RANGE", fmt.Sprintf("relations[%d].confidence_interval must have 2 elements", i))
				} else {
					lo, ok1 := asFiniteFloat(ciArr[0])
					hi, ok2 := asFiniteFloat(ciArr[1])
					if !ok1 || !ok2 || lo < 0 || hi > 1 || lo > hi {
						fail("INVALID_RANGE", fmt.Sprintf("relations[%d].confidence_interval invalid bounds", i))
					}
				}
			}
			src, _ := rel["source_id"].(string)
			dst, _ := rel["target_id"].(string)
			if !evIds[src] && !fnIds[src] {
				fail("DANGLING_REFERENCE", fmt.Sprintf("relations[%d].source_id %q not found", i, src))
			}
			if !evIds[dst] && !fnIds[dst] {
				fail("DANGLING_REFERENCE", fmt.Sprintf("relations[%d].target_id %q not found", i, dst))
			}
			vfRaw, hasVf := rel["valid_from"]
			vtRaw, hasVt := rel["valid_to"]
			if hasVf && vfRaw != nil && hasVt && vtRaw != nil {
				vf, ok1 := asExactInt(vfRaw)
				vt, ok2 := asExactInt(vtRaw)
				if !ok1 || !ok2 || vf > vt {
					fail("INVALID_TEMPORAL_RANGE", fmt.Sprintf("relations[%d] valid_from > valid_to", i))
				}
			}
		}
	}

	if confList, ok := doc["conflicts"].([]any); ok {
		res.ConflictCount = len(confList)
		for i, item := range confList {
			c, ok := item.(map[string]any)
			if !ok {
				fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d] must be object", i))
				continue
			}
			rids, ok := c["relation_ids"].([]any)
			if !ok || len(rids) < 2 {
				fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].relation_ids needs >=2", i))
			} else {
				for _, r := range rids {
					rs, _ := r.(string)
					if !relIds[rs] {
						fail("DANGLING_REFERENCE", fmt.Sprintf("conflicts[%d] unknown relation_id %q", i, rs))
					}
				}
			}
			ct, _ := c["conflict_type"].(string)
			if !validConflictTypes[ct] {
				fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].conflict_type invalid", i))
			}
			rs, _ := c["resolution_state"].(string)
			if !validResStates[rs] {
				fail("INVALID_CONFLICT", fmt.Sprintf("conflicts[%d].resolution_state invalid", i))
			}
		}
	}

	// Compute edx-jcs-v1 SHA-256 excluding integrity
	core := map[string]any{}
	for k, v := range doc {
		if k != "integrity" {
			core[k] = v
		}
	}
	var buf bytes.Buffer
	if err := canonicalizeJcs(core, &buf); err != nil {
		fail("INTEGRITY_MISMATCH", "Canonicalization failed: "+err.Error())
	} else {
		sum := sha256.Sum256(buf.Bytes())
		res.ComputedSha256 = hex.EncodeToString(sum[:])
	}
	expectedSha := ""
	if integ, ok := doc["integrity"].(map[string]any); ok {
		expectedSha, _ = integ["content_sha256"].(string)
	}
	res.ContentShaVerified = expectedSha != "" && res.ComputedSha256 == expectedSha
	if !res.ContentShaVerified {
		fail("INTEGRITY_MISMATCH", fmt.Sprintf("content_sha256 mismatch (expected %q, computed %q)", expectedSha, res.ComputedSha256))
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
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	res := validate(raw)
	out, _ := json.MarshalIndent(res, "", "  ")
	fmt.Println(string(out))
	if !res.OK {
		os.Exit(1)
	}
}
