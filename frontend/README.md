# Frontend

The React + TypeScript client for the Tata Group AI Legal Document Intelligence System.

For the complete project overview, architecture diagrams, feature list, environment configuration, local development, testing, and deployment instructions, see the [root README](../README.md).

## Frontend commands

```bash
npm ci
npm run dev
npm run build
npm run lint
```

The production frontend is built as a static Vite application and served by Nginx on Cloud Run. The backend API base URL and Google OAuth client ID are supplied as Vite build-time environment variables by the deployment workflow.

Main application code is under `src/`; reusable screens and widgets are currently grouped in `src/component/`.
