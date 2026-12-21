# API Documentation

Start with the running backend, then use the guides below for individual tasks.

## 📚 Quick Navigation

**Start Here**: [API Overview](OVERVIEW.md) - Check readiness and find the routes in your build

### Core API Documentation
- **[API Overview](OVERVIEW.md)** - Read-only first request and live OpenAPI schema
- **[API Standards](API_STANDARDS.md)** - API conventions and response formats
- **[API Documentation](API_DOCUMENTATION.md)** - Comprehensive API documentation
- **[API Response Standardization](API_RESPONSE_STANDARDIZATION.md)** - Response format standards
- **[API Contract Testing](API_CONTRACT_TESTING.md)** - Contract testing guide

### LLM Service API
- **[LLM Service API](LLM_SERVICE_API.md)** - LLM integration API

### Mobile & Platform APIs
- **[Mobile Workflow API Guide](MOBILE_WORKFLOW_API_GUIDE.md)** - Mobile-specific APIs
- **[Slack & Asana Endpoints](SLACK_ASANA_ENDPOINTS.md)** - Integration endpoints
- **Office REST APIs** - Endpoint details are listed in the [Office Automation Guide](../guides/ATOM_OFFICE_AUTOMATION_GUIDE.md)

### Authentication
- **[Authentication](AUTHENTICATION.md)** - API authentication and security

## 🔧 Quick Links

- **Local backend origin**: `http://localhost:8001` when started with the default [Quick Start](../getting_started/quick-start.md). Route families have their own prefixes, including `/api/assignments` and `/api/v1/office`.
- **Authentication**: Bearer token (JWT)
- **Content-Type**: `application/json`
- **Rate Limiting**: See deployment configuration

## Assignment read reviews

- `GET /api/assignments/{run_id}` returns the assignment and its operation history.
- `POST /api/assignments/{run_id}/disposition/{step_id}` records a supervisor's decision and note against the expected failed operation. It makes no provider request.
- `POST /api/assignments/{run_id}/retry/{step_id}` starts a new attempt after the source is corrected. Pass the failed operation ID as `expected_operation_id`. An optional `correction_note` can contain up to 300 characters. If the expected operation is stale, refresh the assignment before retrying again.

The original failed read stays in history. A successful recheck adds a separate applied operation, so a later reader can inspect both.

## 📖 Related Documentation

- **Development Overview** - Development setup
- **Security Overview** - Security best practices
- **Integration Overview** - Integration guides
