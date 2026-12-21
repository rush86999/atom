# Development Documentation

Development setup, coding standards, and contribution guidelines.

## 📚 Quick Navigation

### Getting Started
- **[Development Setup](DEVELOPMENT_SETUP.md)** - Local development environment
- **[METHODOLOGY](../development/METHODOLOGY.md)** - Development methodology (in lowercase folder)

### Code Quality
- **[API Development](API_DEVELOPMENT.md)** - API development standards
- **[Code Quality](../development/code-quality.md)** - Testing and style guidelines

### Integration Development
- **[Contributing Integrations](CONTRIBUTING_INTEGRATIONS.md)** - Integration contribution guide

### Episodic Memory
- **[Episodic Memory](../intelligence/episodic-memory.md)** — Memory system overview
- **[Episodic Memory Quick Start](EPISODIC_MEMORY_QUICK_START.md)** — Quick start guide

## 🛠️ Development Setup

Follow the [local quick start](../getting_started/quick-start.md) for supported
versions, setup, and sign-in. From the repository root, use the documented
`make setup` and `make dev` commands to run the full development app.

## 📝 Coding Standards

- **Python**: PEP 8 compliant, type hints required
- **TypeScript**: ESLint + Prettier configured
- **Testing**: pytest for backend, Jest for frontend
- **Documentation**: Update docs with code changes

## 🧪 Testing

```bash
# Backend tests
cd backend
pytest tests/ -v

# Frontend tests
cd frontend-nextjs
npm test

# E2E tests
pytest backend/tests/e2e_ui/ -v
```

## 📖 Related Documentation

- **API Documentation** - API reference
- **[Testing](../testing/README.md)** - Testing guides

---

*Last Updated: April 12, 2026*
