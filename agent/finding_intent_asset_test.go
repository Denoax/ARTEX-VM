package agent

import (
	"encoding/json"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/Autumn-27/artex/db"
)

func TestReportFindingUsesSingleClaimedIntentAssetWhenOmitted(t *testing.T) {
	d := testDB(t)
	defer d.Close()
	task, err := d.CreateTask("finding intent asset", "test", nil, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer d.DeleteTask(task.ID)
	assets := d.Assets()
	if _, err := assets.RegisterTaskAssetScopes(task.ID, []db.ScopeInput{{Kind: "ip", Value: "127.0.0.10"}, {Kind: "ip", Value: "127.0.0.11"}}); err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByHost("127.0.0.10")
	defer assets.DeleteByHost("127.0.0.11")
	assetID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.10:19001/", TaskID: task.ID})
	if err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByIDs([]int64{assetID})
	otherAssetID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.11:19002/", TaskID: task.ID})
	if err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByIDs([]int64{otherAssetID})
	store := d.Exploration(task.ExplorationID)
	intentID, err := store.AddIntent(map[string]any{"summary": "Inspect the synthetic service", "asset_ids": []int64{assetID}}, 8, []int64{assetID}, "planner")
	if err != nil {
		t.Fatal(err)
	}
	worker := NewToolSet(store, "worker")
	worker.SetTaskID(task.ID)
	worker.SetAssetStore(assets, d.Companies())
	worker.SetOwnerNode(intentID)

	checkFinding := func(t *testing.T, field string, want []int64) {
		t.Helper()
		out := callGuardTool(t, worker.addFinding(), fmt.Sprintf(`{"vulnclass":"Synthetic","name":%q,"severity":"low","summary":%q%s}`, t.Name(), "Synthetic observation /"+strings.ReplaceAll(t.Name(), " ", "-"), field))
		if out.IsError {
			t.Fatal(out.Flatten())
		}
		line, _, _ := strings.Cut(out.Flatten(), "\n")
		id, err := strconv.ParseInt(strings.TrimPrefix(line, "finding recorded: "), 10, 64)
		if err != nil {
			t.Fatal(out.Flatten(), err)
		}
		anchors, err := store.NodeAssets([]int64{id})
		if err != nil {
			t.Fatal(err)
		}
		if got := anchors[id]; !slices.Equal(got, want) {
			t.Fatalf("finding node asset anchors = %v, want %v", got, want)
		}
		var findingID int64
		if err := d.QueryRow(`SELECT id FROM findings WHERE node_id=$1`, id).Scan(&findingID); err != nil {
			t.Fatal(err)
		}
		finding, err := d.GetFinding(findingID)
		if err != nil || finding == nil {
			t.Fatalf("standalone finding: %v", err)
		}
		if !slices.Equal(finding.AssetIDs, want) {
			t.Fatalf("standalone finding asset anchors = %v, want %v", finding.AssetIDs, want)
		}
	}

	for _, tc := range []struct {
		name, field string
		want        []int64
	}{
		{"omitted", "", []int64{assetID}},
		{"explicit empty", `,"asset_ids":[]`, nil},
		{"explicit null", `,"asset_ids":null`, nil},
		{"explicit empty alias", `,"ASSET_IDS":[]`, nil},
		{"explicit other asset", fmt.Sprintf(`,"asset_ids":[%d]`, otherAssetID), []int64{otherAssetID}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			checkFinding(t, tc.field, tc.want)
		})
	}
	multiIntentID, err := store.AddIntent(map[string]any{"summary": "Inspect two synthetic services", "asset_ids": []int64{assetID, otherAssetID}}, 8, []int64{assetID, otherAssetID}, "planner")
	if err != nil {
		t.Fatal(err)
	}
	worker.SetOwnerNode(multiIntentID)
	t.Run("omitted on multi asset intent", func(t *testing.T) { checkFinding(t, "", nil) })

	deletedAssetID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.13:19003/", TaskID: task.ID})
	if err != nil {
		t.Fatal(err)
	}
	deletedIntentID, err := store.AddIntent(map[string]any{"summary": "Inspect deleted synthetic service", "asset_ids": []int64{deletedAssetID}}, 8, []int64{deletedAssetID}, "planner")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := assets.DeleteByIDs([]int64{deletedAssetID}); err != nil {
		t.Fatal(err)
	}
	worker.SetOwnerNode(deletedIntentID)
	t.Run("omitted on deleted asset", func(t *testing.T) { checkFinding(t, "", nil) })
	outOfScopeAssetID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.12:19004/"})
	if err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByIDs([]int64{outOfScopeAssetID})
	outOfScopeIntentID, err := store.AddIntent(map[string]any{"summary": "Inspect an unscoped synthetic service", "asset_ids": []int64{outOfScopeAssetID}}, 8, []int64{outOfScopeAssetID}, "planner")
	if err != nil {
		t.Fatal(err)
	}
	worker.SetOwnerNode(outOfScopeIntentID)
	t.Run("omitted on out of scope asset", func(t *testing.T) { checkFinding(t, "", nil) })
}

func TestAddIntentRejectsOutOfScopeAssetAnchor(t *testing.T) {
	d := testDB(t)
	defer d.Close()
	task, err := d.CreateTask("intent asset scope", "test", nil, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer d.DeleteTask(task.ID)
	assets := d.Assets()
	if _, err := assets.RegisterTaskAssetScopes(task.ID, []db.ScopeInput{{Kind: "ip", Value: "127.0.0.20"}}); err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByHost("127.0.0.20")
	inScopeID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.20:19020/", TaskID: task.ID})
	if err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByIDs([]int64{inScopeID})
	outOfScopeID, err := assets.UpsertHTTPService(db.UpsertHTTPServiceReq{URL: "http://127.0.0.21:19021/"})
	if err != nil {
		t.Fatal(err)
	}
	defer assets.DeleteByIDs([]int64{outOfScopeID})
	planner := NewToolSet(d.Exploration(task.ExplorationID), "planner")
	planner.SetTaskID(task.ID)
	planner.SetAssetStore(assets, d.Companies())
	if _, err := planner.addOneIntent(intentItem{Summary: "Inspect allowed service", AssetIDs: []json.RawMessage{json.RawMessage(strconv.FormatInt(inScopeID, 10))}}); err != nil {
		t.Fatalf("in-scope anchor rejected: %v", err)
	}
	if _, err := planner.addOneIntent(intentItem{Summary: "Inspect unscoped service", AssetIDs: []json.RawMessage{json.RawMessage(strconv.FormatInt(outOfScopeID, 10))}}); err == nil || !strings.Contains(err.Error(), "outside this task's asset scope") {
		t.Fatalf("out-of-scope anchor was accepted: %v", err)
	}
}
