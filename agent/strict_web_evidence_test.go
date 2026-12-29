package agent

import (
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/Autumn-27/artex/db"
	"github.com/Autumn-27/artex/evidence"
	"github.com/Autumn-27/artex/traffic"
)

func TestStrictWebEvidenceAdmission(t *testing.T) {
	proof := []db.TrafficRef{{TrafficID: "response-1", Role: "proof"}}
	for _, tc := range []struct {
		name, summary, observed string
		refs                    []db.TrafficRef
		wantError               bool
	}{
		{"rejected summary", "lead rejected after a generic error", "A stack frame with a server path was returned", proof, true},
		{"negative observed impact", "possible leak", "No security impact was observed in the response", proof, true},
		{"no proof reference", "stack leak", "A stack frame with a server path was returned", nil, true},
		{"baseline only", "stack leak", "A stack frame with a server path was returned", []db.TrafficRef{{TrafficID: "response-1", Role: "baseline"}}, true},
		{"positive proof", "stack leak", "A stack frame with a server path was returned", proof, false},
		{"positive claim mentions generic 500", "A generic 500 error exposed an internal stack path", "An internal server file path and line number appeared in the error response", proof, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := validateStrictWebFinding(tc.name, tc.summary, tc.observed, tc.refs)
			if (err != nil) != tc.wantError {
				t.Fatalf("admission error = %v; want error = %v", err, tc.wantError)
			}
		})
	}
}

// The evidence store is real here: a proof ID from another task must not be
// accepted, and a bare 500 must not become a CWE-209 vulnerability. This is the
// failure pattern seen in the local training assessment.
func TestStrictWebEvidenceRecordedWorkflow(t *testing.T) {
	d := testDB(t)
	defer d.Close()
	ensureTestSecrets(t, d)
	task, err := d.CreateTaskWithOptions("strict web finding", "fixture", db.TaskCreateOptions{Launch: db.TaskLaunchOptions{StrictWebEvidence: true}})
	if err != nil {
		t.Fatal(err)
	}
	other, err := d.CreateTask("other capture owner", "fixture", nil, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := d.Exec(`INSERT INTO task_scope(task_id, kind, domain, source, approved_by_operator) VALUES ($1, 'subdomain', $2, 'manual', true)`, task.ID, "other.strict-evidence.example.test"); err != nil {
		t.Fatal(err)
	}
	if _, err := d.Exec(`INSERT INTO task_scope(task_id, kind, net, source, approved_by_operator) VALUES ($1, 'ip', '127.0.0.1/32', 'manual', true)`, task.ID); err != nil {
		t.Fatal(err)
	}
	strictRequired := NewToolSet(d.Exploration(task.ExplorationID), "worker").addFinding().InputSchema()["required"].([]string)
	legacyRequired := NewToolSet(d.Exploration(other.ExplorationID), "worker").addFinding().InputSchema()["required"].([]string)
	for _, field := range []string{"observed_impact", "traffic_refs"} {
		if !slices.Contains(strictRequired, field) || slices.Contains(legacyRequired, field) {
			t.Fatalf("schema requirement %q: strict=%v ordinary=%v", field, strictRequired, legacyRequired)
		}
	}
	foreignAssetID, err := d.Assets().UpsertHTTPService(db.UpsertHTTPServiceReq{
		URL: "http://foreign.strict-evidence.example.test/", TaskID: other.ID,
	})
	if err != nil {
		t.Fatal(err)
	}
	wrongServiceID, err := d.Assets().UpsertHTTPService(db.UpsertHTTPServiceReq{
		URL: "http://other.strict-evidence.example.test/", TaskID: task.ID,
	})
	if err != nil {
		t.Fatal(err)
	}
	wrongPortServiceID, err := d.Assets().UpsertHTTPService(db.UpsertHTTPServiceReq{
		URL: "http://127.0.0.1:3001/", TaskID: task.ID,
	})
	if err != nil {
		t.Fatal(err)
	}
	wrongEndpointID, err := d.Assets().UpsertEndpoint(db.UpsertEndpointReq{
		URL: "http://127.0.0.1:3001/private", Method: "GET", TaskID: task.ID,
	})
	if err != nil {
		t.Fatal(err)
	}
	matchingServiceID, err := d.Assets().UpsertHTTPService(db.UpsertHTTPServiceReq{
		URL: "http://127.0.0.1:3000/", TaskID: task.ID,
	})
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		_, _ = d.DeleteFindingsByTask(task.ID)
		_ = d.DeleteTask(task.ID)
		_ = d.DeleteTask(other.ID)
		_, _ = d.Exec(`DELETE FROM assets WHERE id=$1`, foreignAssetID)
		_, _ = d.Exec(`DELETE FROM assets WHERE id=$1`, wrongServiceID)
		_, _ = d.Exec(`DELETE FROM assets WHERE id=$1`, wrongPortServiceID)
		_, _ = d.Exec(`DELETE FROM assets WHERE id=$1`, wrongEndpointID)
		_, _ = d.Exec(`DELETE FROM assets WHERE id=$1`, matchingServiceID)
	}()
	prev := FindingTrafficBindingEnabled()
	SetFindingTrafficBindingEnabled(func() bool { return true })
	t.Cleanup(func() { SetFindingTrafficBindingEnabled(prev) })
	tr, err := traffic.Open(t.TempDir(), "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()
	record := func(owner int64, path, status, body string) string {
		t.Helper()
		id, err := tr.RecordWireExchange(traffic.WireExchange{
			TaskID: strconv.FormatInt(owner, 10), Method: "GET", URL: "http://127.0.0.1:3000" + path,
			RequestHead:  []byte("GET " + path + " HTTP/1.1\r\nHost: 127.0.0.1:3000\r\n\r\n"),
			ResponseHead: []byte("HTTP/1.1 " + status + "\r\nContent-Type: text/html\r\n\r\n"), ResponseBody: []byte(body),
		})
		if err != nil {
			t.Fatal(err)
		}
		return id
	}
	normal := record(task.ID, "/", "200 OK", "<html>normal page</html>")
	bare := record(task.ID, "/api/missing", "500 Internal Server Error", "Internal Server Error")
	stack := record(task.ID, "/rest/missing", "500 Internal Server Error", "Error: unknown route\n    at serve (/juice-shop/build/routes/angular.js:18:18)")
	foreign := record(other.ID, "/rest/missing", "500 Internal Server Error", "Error: unknown route\n    at serve (/juice-shop/build/routes/angular.js:18:18)")
	ts := NewToolSet(d.Exploration(task.ExplorationID), "worker-1")
	ts.SetTaskID(task.ID)
	ts.SetFindingRecorder(evidence.New(d, tr, t.TempDir()))
	ts.SetAssetStore(d.Assets(), d.Companies())
	call := func(summary, impact string, assetIDs []int64, ids ...string) string {
		t.Helper()
		refs := []db.TrafficRef{{TrafficID: normal, Role: "baseline"}}
		for _, id := range ids {
			refs = append(refs, db.TrafficRef{TrafficID: id, Role: "proof"})
		}
		payload := map[string]any{
			"vulnclass": "CWE-209", "name": "Stack trace disclosure", "severity": "low",
			"summary": summary, "observed_impact": impact, "traffic_refs": refs,
		}
		if assetIDs != nil {
			payload["asset_ids"] = assetIDs
		}
		input, err := json.Marshal(payload)
		if err != nil {
			t.Fatal(err)
		}
		return callGuardTool(t, ts.addFinding(), string(input)).Flatten()
	}
	positive := "An internal server file path and line number appeared in the error response"
	for _, tc := range []struct {
		name, summary, impact string
		proof                 string
		assetIDs              []int64
	}{
		{"rejected lead", "Lead rejected: generic error only", positive, stack, nil},
		{"missing observation without proof", "Stack details exposed", "", bare, nil},
		{"bare server error", "Stack details exposed", positive, bare, nil},
		{"another task's capture", "Stack details exposed", positive, foreign, nil},
		{"another task's asset", "Stack details exposed", positive, stack, []int64{foreignAssetID}},
		{"wrong service asset", "Stack details exposed", positive, stack, []int64{wrongServiceID}},
		{"wrong service port", "Stack details exposed", positive, stack, []int64{wrongPortServiceID}},
		{"wrong endpoint port", "Stack details exposed", positive, stack, []int64{wrongEndpointID}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := call(tc.summary, tc.impact, tc.assetIDs, tc.proof)
			if !strings.Contains(got, "NOT registered") || len(findingNodes(t, ts)) != 0 {
				t.Fatalf("unproven finding was registered: %s", got)
			}
		})
	}
	ambiguous, _ := json.Marshal(map[string]any{
		"vulnclass": "CWE-209", "name": "Stack trace disclosure and XSS", "severity": "low",
		"summary":         "The error response allegedly exposed a stack and script injection",
		"observed_impact": positive,
		"traffic_refs":    []db.TrafficRef{{TrafficID: normal, Role: "baseline"}, {TrafficID: bare, Role: "proof"}},
	})
	gotAmbiguous := callGuardTool(t, ts.addFinding(), string(ambiguous)).Flatten()
	if !strings.Contains(gotAmbiguous, "multiple recognized impact classes") || len(findingNodes(t, ts)) != 0 {
		t.Fatalf("ambiguous strict finding was registered: %s", gotAmbiguous)
	}
	barePathClaim, _ := json.Marshal(map[string]any{
		"vulnclass": "information_exposure", "name": "Internal Path Disclosure in Error Response",
		"severity": "low", "summary": "A bare server error allegedly exposed an internal path",
		"observed_impact": positive,
		"traffic_refs":    []db.TrafficRef{{TrafficID: bare, Role: "proof"}},
	})
	barePathResult := callGuardTool(t, ts.addFinding(), string(barePathClaim)).Flatten()
	if !strings.Contains(barePathResult, "NOT registered") || len(findingNodes(t, ts)) != 0 {
		t.Fatalf("bare 500 was registered as internal path disclosure: %s", barePathResult)
	}
	wrongIntentID, err := d.Exploration(task.ExplorationID).AddIntent(
		map[string]any{"summary": "Inspect a different service", "asset_ids": []int64{wrongServiceID}},
		8, []int64{wrongServiceID}, "planner",
	)
	if err != nil {
		t.Fatal(err)
	}
	ts.SetOwnerNode(wrongIntentID)
	inferredMismatch := call("Stack details exposed through the current intent", positive, nil, stack)
	if !strings.Contains(inferredMismatch, "does not match service asset_id") || len(findingNodes(t, ts)) != 0 {
		t.Fatalf("inferred wrong service was registered: %s", inferredMismatch)
	}
	multiIntentID, err := d.Exploration(task.ExplorationID).AddIntent(
		map[string]any{"summary": "Inspect the target service and a second scoped service", "asset_ids": []int64{matchingServiceID, wrongServiceID}},
		8, []int64{matchingServiceID, wrongServiceID}, "planner",
	)
	if err != nil {
		t.Fatal(err)
	}
	ts.SetOwnerNode(multiIntentID)
	got := call("The unauthenticated error exposed server stack details", "", nil, stack)
	if !strings.HasPrefix(got, "finding recorded:") || len(findingNodes(t, ts)) != 1 {
		t.Fatalf("oracle-backed CWE-209 impact was not recorded: %s", got)
	}
	nodeID := findingNodes(t, ts)[0].ID
	anchors, err := d.Exploration(task.ExplorationID).NodeAssets([]int64{nodeID})
	if err != nil || !slices.Equal(anchors[nodeID], []int64{matchingServiceID}) {
		t.Fatalf("multi-asset intent proof inferred anchors = %v, err=%v", anchors[nodeID], err)
	}
	var count int
	if err := d.QueryRowContext(context.Background(), `SELECT count(*) FROM finding_traffic_bindings ft JOIN findings f ON f.id=ft.finding_id WHERE f.task_id=$1`, task.ID).Scan(&count); err != nil {
		t.Fatal(err)
	}
	if count != 2 {
		t.Fatalf("bound evidence count = %d, want baseline and proof", count)
	}
	secondStack := record(task.ID, "/api/another-missing", "500 Internal Server Error",
		"Error: another unknown route\n    at serve (/juice-shop/build/routes/angular.js:18:18)")
	duplicatePayload, _ := json.Marshal(map[string]any{
		"vulnclass": "information_exposure", "name": "CWE-209: Internal Path Disclosure in Error Response",
		"severity": "low", "summary": "A second route exposes the same internal stack frame",
		"asset_ids": []int64{matchingServiceID}, "force_register": true,
		"traffic_refs": []db.TrafficRef{{TrafficID: normal, Role: "baseline"}, {TrafficID: secondStack, Role: "proof"}},
	})
	duplicate := callGuardTool(t, ts.addFinding(), string(duplicatePayload)).Flatten()
	if !strings.Contains(duplicate, "finding matched existing") || len(findingNodes(t, ts)) != 1 {
		t.Fatalf("same-stack duplicate was registered: %s", duplicate)
	}
	var findingID int64
	if err := d.QueryRowContext(context.Background(), `SELECT id FROM findings WHERE task_id=$1 ORDER BY id LIMIT 1`, task.ID).Scan(&findingID); err != nil {
		t.Fatal(err)
	}
	bound, err := d.GetFindingTraffic(context.Background(), findingID)
	if err != nil {
		t.Fatal(err)
	}
	foundSecondProof := false
	for _, binding := range bound.Bindings {
		foundSecondProof = foundSecondProof || binding.Snapshot.SourceTrafficID == secondStack
	}
	if !foundSecondProof {
		t.Fatalf("duplicate proof was not bound to the existing finding: %+v", bound.Bindings)
	}
	if _, err := d.Exec(`UPDATE exploration_nodes SET payload=jsonb_set(payload,'{status}','"false_positive"',true) WHERE id=$1`, nodeID); err != nil {
		t.Fatal(err)
	}
	dismissed := call("A new report after a dismissed graph finding", positive, nil, secondStack)
	if !strings.HasPrefix(dismissed, "finding recorded:") || len(findingNodes(t, ts)) != 2 {
		t.Fatalf("new proof merged into a dismissed graph finding: %s", dismissed)
	}
	var activeFindingID int64
	if err := d.QueryRowContext(context.Background(), `SELECT id FROM findings WHERE task_id=$1 ORDER BY id DESC LIMIT 1`, task.ID).Scan(&activeFindingID); err != nil {
		t.Fatal(err)
	}
	if _, err := d.Exec(`UPDATE findings SET asset_ids='[]' WHERE id=$1`, activeFindingID); err != nil {
		t.Fatal(err)
	}
	ts.SetOwnerNode(0)
	anchoredPayload, _ := json.Marshal(map[string]any{
		"vulnclass": "CWE-209", "name": "Stack trace disclosure on the scoped service",
		"severity": "low", "summary": "This report carries a verified service anchor",
		"observed_impact": positive, "asset_ids": []int64{matchingServiceID},
		"traffic_refs": []db.TrafficRef{{TrafficID: normal, Role: "baseline"}, {TrafficID: secondStack, Role: "proof"}},
	})
	anchored := callGuardTool(t, ts.addFinding(), string(anchoredPayload)).Flatten()
	if !strings.HasPrefix(anchored, "finding recorded:") || len(findingNodes(t, ts)) != 3 {
		t.Fatalf("anchored report merged into unanchored finding: %s", anchored)
	}
}
