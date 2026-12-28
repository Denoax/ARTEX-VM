package server

// WithVMControllerOnly restricts a host ARTEX instance to authenticated
// VM workspace power control. It must be set before New starts background work.
func WithVMControllerOnly() Option {
	return func(s *Server) { s.controllerOnly = true }
}
