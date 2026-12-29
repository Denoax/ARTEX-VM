package agent

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/url"
	"strings"
	"sync"

	"github.com/Autumn-27/artex/db"
)

var strictCWE209ReportLocks [64]sync.Mutex

func lockStrictCWE209Report(taskID int64) func() {
	lock := &strictCWE209ReportLocks[taskID%int64(len(strictCWE209ReportLocks))]
	lock.Lock()
	return lock.Unlock
}

// validateStrictWebFinding keeps an explicit negative result or an unproven
// web claim out of the vulnerability table. The evidence recorder validates
// and binds the referenced exchanges atomically after this admission check.
func validateStrictWebFinding(name, summary, observedImpact string, refs []db.TrafficRef) error {
	for _, field := range []string{name, summary, observedImpact} {
		claim := strings.ToLower(strings.TrimSpace(field))
		for _, prefix := range []string{
			"lead rejected", "finding rejected", "false positive", "not a vulnerability",
			"no vulnerability", "no security-relevant", "no security impact",
			"generic error only", "no issue found",
		} {
			if strings.HasPrefix(claim, prefix) {
				return errors.New("strict web evidence: rejected leads belong in record_fact, not report_finding")
			}
		}
	}
	impact := strings.TrimSpace(observedImpact)
	if len([]rune(impact)) < 20 || strings.EqualFold(impact, "none") ||
		strings.HasPrefix(strings.ToLower(impact), "no impact") {
		return errors.New("strict web evidence: observed_impact must describe a concrete positive effect visible in the proof response")
	}
	if len(refs) == 0 {
		return errors.New("strict web evidence: cite a same-task proof exchange; record an unverified lead as a fact")
	}
	for _, ref := range refs {
		if ref.Role == "proof" || ref.Role == "verification" {
			return nil
		}
	}
	return errors.New("strict web evidence: at least one traffic_ref needs role proof or verification")
}

// strictProofMatchesServices prevents a response from one HTTP authority being
// attached to a finding anchored to another service or endpoint in the task.
func strictProofMatchesServices(ctx context.Context, taskID int64, assets []*db.Asset, refs []db.TrafficRef, reader FindingExchangeReader) error {
	var services []*db.Asset
	for _, asset := range assets {
		if (asset.Type == "service" || asset.Type == "endpoint") && asset.URL != "" {
			services = append(services, asset)
		}
	}
	if len(services) == 0 {
		return nil
	}
	proofAuthorities := make(map[string]bool)
	for _, ref := range refs {
		if ref.Role != "proof" && ref.Role != "verification" {
			continue
		}
		x, err := reader.FindingExchange(ctx, taskID, ref.TrafficID)
		if err != nil {
			return fmt.Errorf("strict web evidence: cannot read proof exchange %s: %w", ref.TrafficID, err)
		}
		if authority, ok := strictServiceAuthority(x.URL); ok {
			proofAuthorities[authority] = true
		}
	}
	for _, service := range services {
		authority, ok := strictServiceAuthority(service.URL)
		if !ok || !proofAuthorities[authority] {
			return fmt.Errorf("strict web evidence: proof response does not match service asset_id %d; finding NOT registered", service.ID)
		}
	}
	return nil
}

// strictUniqueServiceForProof picks a service from a multi-asset intent only
// when every cited proof came from one authority and exactly one scoped service
// in that intent represents it. A model-supplied empty asset list never calls
// this helper.
func strictUniqueServiceForProof(ctx context.Context, taskID int64, inherited []int64, assets *db.AssetStore, refs []db.TrafficRef, reader FindingExchangeReader) int64 {
	if assets == nil || reader == nil || len(inherited) < 2 {
		return 0
	}
	scoped, err := assets.GetByIDsInScope(taskID, inherited)
	if err != nil {
		return 0
	}
	allowed := make(map[int64]bool, len(scoped))
	for _, asset := range scoped {
		allowed[asset.ID] = true
	}
	for _, id := range inherited {
		if !allowed[id] {
			return 0
		}
	}
	authority := ""
	for _, ref := range refs {
		if ref.Role != "proof" && ref.Role != "verification" {
			continue
		}
		x, err := reader.FindingExchange(ctx, taskID, ref.TrafficID)
		if err != nil {
			return 0
		}
		got, ok := strictServiceAuthority(x.URL)
		if !ok || (authority != "" && got != authority) {
			return 0
		}
		authority = got
	}
	if authority == "" {
		return 0
	}
	var match int64
	for _, asset := range scoped {
		if asset.Type != "service" {
			continue
		}
		got, ok := strictServiceAuthority(asset.URL)
		if !ok || got != authority {
			continue
		}
		if match != 0 {
			return 0
		}
		match = asset.ID
	}
	return match
}

func strictServiceAuthority(raw string) (string, bool) {
	u, err := url.Parse(raw)
	if err != nil || u.Hostname() == "" {
		return "", false
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "http" && scheme != "https" {
		return "", false
	}
	port := u.Port()
	if port == "" {
		if scheme == "https" {
			port = "443"
		} else {
			port = "80"
		}
	}
	return scheme + "://" + net.JoinHostPort(strings.ToLower(u.Hostname()), port), true
}

// strictCWE209ProofSignature identifies the first application stack frame
// from every cited proof. It abstains if the proofs disagree or cannot be read.
func strictCWE209ProofSignature(ctx context.Context, taskID int64, refs []db.TrafficRef, reader FindingExchangeReader) string {
	if reader == nil {
		return ""
	}
	signature := ""
	for _, ref := range refs {
		if ref.Role != "proof" && ref.Role != "verification" {
			continue
		}
		x, err := reader.FindingExchange(ctx, taskID, ref.TrafficID)
		if err != nil || !x.Answer.Whole {
			return ""
		}
		authority, ok := strictServiceAuthority(x.URL)
		if !ok {
			return ""
		}
		frame := ""
		for _, match := range impactStackPathRe.FindAll(x.Answer.Body, 32) {
			pathStart := bytes.IndexByte(match, '/')
			if pathStart < 0 {
				continue
			}
			candidate := string(match[pathStart:])
			if !strings.Contains(candidate, "/node_modules/") {
				frame = candidate
				break
			}
		}
		if frame == "" {
			return ""
		}
		current := authority + "|" + frame
		if signature != "" && signature != current {
			return ""
		}
		signature = current
	}
	return signature
}

// strictCWE209Duplicate narrows cross-endpoint deduplication to one task,
// one HTTP authority, and one internal application stack frame. It never
// merges a dismissed finding, and the normal duplicate path appends new proof.
func (t *ToolSet) strictCWE209Duplicate(ctx context.Context, refs []db.TrafficRef, candidateAssetIDs []int64) (findingFingerprintMatch, bool) {
	reader, ok := t.findingRecorder.(FindingExchangeReader)
	if !ok || t.ts == nil || t.taskID <= 0 {
		return findingFingerprintMatch{}, false
	}
	signature := strictCWE209ProofSignature(ctx, t.taskID, refs, reader)
	if signature == "" {
		return findingFingerprintMatch{}, false
	}
	nodes, err := t.ts.ListByKind(db.KindFinding, 100)
	if err != nil || len(nodes) == 0 || t.ts.PopulateFindingTrafficIDs(nodes) != nil {
		return findingFingerprintMatch{}, false
	}
	ids := make([]int64, 0, len(nodes))
	for _, node := range nodes {
		if node != nil && node.FindingID > 0 {
			ids = append(ids, node.FindingID)
		}
	}
	meta, err := t.ts.FindingDedupMetadata(ids)
	if err != nil {
		return findingFingerprintMatch{}, false
	}
	for _, node := range nodes {
		if node == nil || node.FindingID <= 0 || isDismissedFindingStatus(meta[node.FindingID].Status) ||
			isDismissedFindingStatus(findingPayloadStatus(node)) {
			continue
		}
		if len(candidateAssetIDs) > 0 {
			oldAssets := make(map[int64]bool, len(meta[node.FindingID].AssetIDs))
			for _, id := range meta[node.FindingID].AssetIDs {
				oldAssets[id] = true
			}
			sharedAnchor := false
			for _, id := range candidateAssetIDs {
				sharedAnchor = sharedAnchor || oldAssets[id]
			}
			if !sharedAnchor {
				continue // do not lose a verified asset anchor to an older unanchored finding
			}
		}
		var claim struct {
			VulnClass string `json:"vulnclass"`
			Name      string `json:"name"`
		}
		if json.Unmarshal(node.Payload, &claim) != nil {
			continue
		}
		class, _ := impactClassOf(db.RecordFindingInput{VulnClass: claim.VulnClass, Name: claim.Name})
		if class != impactClassErrorDisclosure {
			continue
		}
		bound, err := t.ts.FindingTrafficForTask(ctx, t.taskID, node.FindingID)
		if err != nil || bound == nil {
			continue
		}
		oldRefs := make([]db.TrafficRef, 0, len(bound.Bindings))
		for _, binding := range bound.Bindings {
			oldRefs = append(oldRefs, db.TrafficRef{TrafficID: binding.Snapshot.SourceTrafficID, Role: binding.Role})
		}
		if strictCWE209ProofSignature(ctx, t.taskID, oldRefs, reader) == signature {
			hash := sha256.Sum256([]byte(signature))
			return findingFingerprintMatch{FindingID: node.FindingID, NodeID: node.ID,
				Fingerprint: fmt.Sprintf("cwe209-stack:%x", hash[:12])}, true
		}
	}
	return findingFingerprintMatch{}, false
}
