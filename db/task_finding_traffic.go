package db

import (
	"context"
)

// FindingTrafficForTask reads bound evidence only for a finding belonging to
// this exploration and task. The strict web deduplicator uses it to compare
// proof responses without crossing task boundaries.
func (s *ExplorationStore) FindingTrafficForTask(ctx context.Context, taskID, findingID int64) (*FindingTraffic, error) {
	var ownedID int64
	err := s.db.QueryRowContext(ctx, `SELECT f.id FROM findings f
JOIN exploration_nodes n ON n.id=f.node_id
WHERE f.id=$1 AND f.task_id=$2 AND n.exploration_id=$3`, findingID, taskID, s.expID).Scan(&ownedID)
	if err != nil {
		return nil, err
	}
	return s.db.GetFindingTraffic(ctx, ownedID)
}
