// Jenkins pipeline with the same stages as the GitHub Actions workflow:
// lint, unit (with coverage), API contract tests over HTTP, Playwright end to end.
//
// Not run on a Jenkins server yet: written to mirror the Actions jobs and
// checked only by reading. Needs an agent with Python 3.12, Node 22, Docker
// with the compose plugin, and network access to install dependencies.

pipeline {
    agent any

    options {
        timestamps()
        timeout(time: 45, unit: 'MINUTES')
        disableConcurrentBuilds()
    }

    environment {
        LLM_PROVIDER = 'mock'
        BUN_VERSION = '1.4.2'
        COMPOSE = 'docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml'
    }

    stages {
        stage('Install') {
            steps {
                sh '''
                    python3 -m venv backend/.venv
                    backend/.venv/bin/pip install -e "backend[dev]"
                    cd frontend && npx --yes bun@${BUN_VERSION} install --frozen-lockfile
                    cd ../e2e && npm ci
                '''
            }
        }

        stage('Lint') {
            steps {
                sh '''
                    cd backend && .venv/bin/ruff check . && .venv/bin/mypy
                    cd ../frontend && npx bun@${BUN_VERSION} run typecheck
                    cd ../e2e && npm run typecheck
                '''
            }
        }

        stage('Unit') {
            steps {
                sh '''
                    cd backend && .venv/bin/pytest --cov --cov-report=term --cov-report=xml --junitxml=unit-results.xml
                    .venv/bin/pytest ../scripts/tests -p no:cacheprovider
                    cd ../frontend && npx bun@${BUN_VERSION} run coverage
                '''
            }
            post {
                always {
                    junit allowEmptyResults: true, testResults: 'backend/unit-results.xml'
                }
            }
        }

        stage('API contract') {
            environment {
                RATE_LIMIT_WINDOW_SECONDS = '60'
                RATE_LIMIT_WRITE_REQUESTS = '60'
                RATE_LIMIT_INSIGHT_REQUESTS = '10'
                API_BASE_URL = 'http://127.0.0.1:8010'
            }
            steps {
                sh '${COMPOSE} up -d --build --wait'
                sh 'cd backend && .venv/bin/pytest tests_api -m api -rs --junitxml=api-results.xml'
            }
            post {
                always {
                    junit allowEmptyResults: true, testResults: 'backend/api-results.xml'
                    sh '${COMPOSE} down -v'
                }
            }
        }

        stage('E2E') {
            environment {
                RATE_LIMIT_WRITE_REQUESTS = '0'
                RATE_LIMIT_INSIGHT_REQUESTS = '0'
                E2E_BASE_URL = 'http://127.0.0.1:8080'
                CI = 'true'
            }
            steps {
                sh '${COMPOSE} up -d --build --wait'
                sh 'cd e2e && npx playwright install --with-deps chromium && npx playwright test'
            }
            post {
                failure {
                    sh '${COMPOSE} logs --no-color > e2e/stack.log || true'
                    archiveArtifacts allowEmptyArchive: true,
                        artifacts: 'e2e/playwright-report/**, e2e/test-results/**, e2e/stack.log'
                }
                always {
                    sh '${COMPOSE} down -v'
                }
            }
        }
    }
}
