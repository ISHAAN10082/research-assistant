"""
Jarvis Agents Module - Complete API-First Coding Agent
Built for: 24GB MacBook Air, zero local model requirements

Complete Architecture:
├── loop.py              - Minimal agent loop (pi-agent inspired, 4 tools)
├── orchestration.py      - Cumulative batch processor for heavy projects
├── memory.py            - Session/project memory with temporal decay
├── checkpoint.py         - Editing checkpoints with save/restore/revert
├── error_recovery.py    - Circuit breakers, retries, fallbacks, DLQ
├── cleanup.py           - Resource management, automatic cleanup, shutdown
├── context.py           - Context compression, smart truncation
├── resources.py         - Free resource aggregator, quota management
├── config.py            - All API configurations
└── integrations/
    ├── llm.py           - Multi-provider LLM (Groq, Cerebras, SambaNova, Gemini)
    └── search.py        - Free search (OpenAlex, Tavily, Exa, GitHub)
└── optimization/
    ├── __init__.py
    └── latency.py       - Streaming, caching, connection pooling, health monitoring

Usage:
    from jarvis.agents import MinimalAgentLoop

    agent = MinimalAgentLoop(config)
    result = await agent.run("Build a Flask API with auth")

SOTA Stack (March 2026):
- Groq Kimi K2: 43.8% on SWE-bench (free tier)
- Cerebras: 3,115 tok/s (free tier)
- SambaNova: 750K tokens/day (free tier)
- OpenAlex: 250M+ papers (free, no key)
- Tavily: Real-time search (1K/month free)
"""
from .loop import MinimalAgentLoop, ToolResult, Session
from .orchestration import CumulativeBatchProcessor, Batch, Task
from .memory import ProjectMemory, SessionMemory, GlobalMemory
from .checkpoint import CheckpointManager, AtomicEditor, checkpoint_manager, atomic_editor
from .error_recovery import (
    ErrorRecoveryOrchestrator,
    CircuitBreaker,
    RetryConfig,
    AgentError,
    ErrorCategory,
    error_recovery
)
from .cleanup import (
    CleanupManager,
    ResourceTracker,
    MemoryManager,
    ShutdownManager,
    LogRotation,
    _cleanup_manager,
    _resource_tracker,
    _memory_manager
)
from .context import (
    ContextCompressor,
    SlidingWindowContext,
    ContextBuffer,
    estimate_tokens,
    estimate_tokens_messages
)
from .resources import (
    QuotaManager,
    SmartProviderSelector,
    FreeResourceAggregator,
    resource_aggregator
)
from .config import PROVIDERS, SEARCH_PROVIDERS, TOOL_CONFIG, AGENT_CONFIG
from .graph_intelligence import (
    RepoGraph,
    MCTSNavigator,
    analyze_codebase,
    compute_bottlenecks,
    spectral_modules,
    co_change_graph,
    hotspots,
    generate_test_skeleton,
    dars_resample,
)
from .mcp_client import MCPClient, MCPRegistry, MCPTool, MCPError
from .sota_patterns import (
    EventStream,
    EventType,
    localize_files,
    DecisionLogger,
    evaluate_decision_logs,
    run_weekly_optimization,
)
from .debate import DebateOrchestrator, DebateResult, get_debate_orchestrator
from .eval import EvalRunner, EvalCase, EvalSuiteResult, BUILTIN_CASES
from .finetune import MLXFineTuner, DataPreparer, register_adapter, get_registered_adapter, get_registry_info
from .personas import PersonaSpec, PERSONAS, DOMAINS, DOMAIN_ROSTERS, BRIDGE_NODES, detect_relevant_domains, build_persona_prompt
from .pantheon import PantheonEngine, PantheonResult, format_report as format_pantheon_report, get_pantheon_engine  # noqa: E501

# ── Previously orphaned modules — now all wired in ────────────────────────────
# These use lazy imports internally (loop.py calls them at runtime) but we
# expose their key symbols here so the whole surface area is importable.
from .benchmark import BenchmarkResult, BenchmarkSuite, run_full_benchmark, run_tier_benchmarks, get_process_memory_mb  # noqa: E501
from .code_intelligence import parse_file, build_repo_map, RepoMap, FileAnalysis, Symbol  # noqa: E501
from .diagnostics import Diagnosis, diagnose_traceback, diagnose_test_failure
from .environment import ExecResult, run_python, run_command, run_node, detect_language
from .heartbeat import HealthStatus, check_health, run_heartbeat
from .languages import LanguageRecommendation, recommend_language, recommend_for_files
from .library_discovery import LibraryInfo, discover_for_task, search_pypi, search_npm, verify_library  # noqa: E501
from .open_scale import SourceResult, route_and_search, search_openalex, search_arxiv, search_gdelt  # noqa: E501
from .planner import TaskNode, ExecutionPlan, DAGExecutor, build_coding_plan, build_research_plan  # noqa: E501
from .research_pipeline import ResearchTier, ResearchReport, research, pre_code_research, classify_research_tier  # noqa: E501
from .sub_agents import AgentType, AgentCapability, Artifact, AgentResult, SubAgentRunner
from .templates import ArchTemplate, get_template, match_template
from .verification import LintResult, TestResult, lint_and_fix, typecheck_python, run_tests, verify_file  # noqa: E501
from .connectors import (  # noqa: E501
    PredictionEngine, PredictionResult, format_prediction, get_prediction_engine,
    WorkflowEngine, WorkflowResult, format_workflow, get_workflow_engine,
    AgentMemoryStore, get_memory_store,
    run_full_bench, run_finetune,
    recall_create_bot, recall_get_transcript,
    discover_libraries, diagnose_error,
)

# ── Tools subpackage (math, browser, data, documents) ────────────────────────
from .tools import (  # noqa: E501
    solve_equation, simplify_expression, differentiate, integrate,
    series_expand, matrix_operations, verify_numerically,
)
from .tools.browser_tools import PageContent, fetch_page, fetch_documentation, search_docs
from .tools.data_tools import load_csv, load_parquet, query_sql, profile_data, aggregate, describe  # noqa: E501
from .tools.doc_tools import render_mermaid, render_typst, render_manim, generate_mermaid_diagram  # noqa: E501

# ── Optimization subpackage (caching, pooling, streaming, prefetch) ──────────
from .optimization import (  # noqa: E501
    SemanticCache, ConnectionPool, ProviderHealthMonitor,
    StreamingOptimizer, RequestPrefetcher, LatencyOptimizer,
)

__all__ = [
    # Core Agent
    "MinimalAgentLoop",
    "ToolResult",
    "Session",

    # Batch Processing
    "CumulativeBatchProcessor",
    "Batch",
    "Task",

    # Memory
    "ProjectMemory",
    "SessionMemory",
    "GlobalMemory",

    # Checkpoint & Editing
    "CheckpointManager",
    "AtomicEditor",
    "checkpoint_manager",
    "atomic_editor",

    # Error Recovery
    "ErrorRecoveryOrchestrator",
    "CircuitBreaker",
    "RetryConfig",
    "AgentError",
    "ErrorCategory",
    "error_recovery",

    # Cleanup & Resources
    "CleanupManager",
    "ResourceTracker",
    "MemoryManager",
    "ShutdownManager",
    "LogRotation",
    "_cleanup_manager",
    "_resource_tracker",
    "_memory_manager",

    # Context Management
    "ContextCompressor",
    "SlidingWindowContext",
    "ContextBuffer",
    "estimate_tokens",
    "estimate_tokens_messages",

    # Resource Aggregation
    "QuotaManager",
    "SmartProviderSelector",
    "FreeResourceAggregator",
    "resource_aggregator",

    # Configuration
    "PROVIDERS",
    "SEARCH_PROVIDERS",
    "TOOL_CONFIG",
    "AGENT_CONFIG",

    # Graph Intelligence
    "RepoGraph",
    "MCTSNavigator",
    "analyze_codebase",
    "compute_bottlenecks",
    "spectral_modules",
    "co_change_graph",
    "hotspots",
    "generate_test_skeleton",
    "dars_resample",

    # MCP Protocol
    "MCPClient",
    "MCPRegistry",
    "MCPTool",
    "MCPError",

    # SOTA Patterns (OpenHands + MoatlessTools + OpenClaw)
    "EventStream",
    "EventType",
    "localize_files",
    "DecisionLogger",
    "evaluate_decision_logs",
    "run_weekly_optimization",

    # Multi-agent debate
    "DebateOrchestrator",
    "DebateResult",
    "get_debate_orchestrator",

    # Eval harness
    "EvalRunner",
    "EvalCase",
    "EvalSuiteResult",
    "BUILTIN_CASES",

    # MLX fine-tuning
    "MLXFineTuner",
    "DataPreparer",
    "register_adapter",
    "get_registered_adapter",
    "get_registry_info",

    # Pantheon — multi-domain epistemic simulation
    "PersonaSpec",
    "PERSONAS",
    "DOMAINS",
    "DOMAIN_ROSTERS",
    "BRIDGE_NODES",
    "detect_relevant_domains",
    "build_persona_prompt",
    "PantheonEngine",
    "PantheonResult",
    "format_pantheon_report",
    "get_pantheon_engine",

    # Benchmark (latency, memory profiling)
    "BenchmarkResult",
    "BenchmarkSuite",
    "run_full_benchmark",
    "run_tier_benchmarks",
    "get_process_memory_mb",

    # Code Intelligence (AST, repo map)
    "parse_file",
    "build_repo_map",
    "RepoMap",
    "FileAnalysis",
    "Symbol",

    # Diagnostics (error analysis)
    "Diagnosis",
    "diagnose_traceback",
    "diagnose_test_failure",

    # Sandboxed Execution
    "ExecResult",
    "run_python",
    "run_command",
    "run_node",
    "detect_language",

    # Heartbeat (self-improvement)
    "HealthStatus",
    "check_health",
    "run_heartbeat",

    # Language Selection
    "LanguageRecommendation",
    "recommend_language",
    "recommend_for_files",

    # Library Discovery
    "LibraryInfo",
    "discover_for_task",
    "search_pypi",
    "search_npm",
    "verify_library",

    # Open Scale (13 data sources)
    "SourceResult",
    "route_and_search",
    "search_openalex",
    "search_arxiv",
    "search_gdelt",

    # DAG Planner
    "TaskNode",
    "ExecutionPlan",
    "DAGExecutor",
    "build_coding_plan",
    "build_research_plan",

    # Research Pipeline
    "ResearchTier",
    "ResearchReport",
    "research",
    "pre_code_research",
    "classify_research_tier",

    # Sub-Agents (code-as-action)
    "AgentType",
    "AgentCapability",
    "Artifact",
    "AgentResult",
    "SubAgentRunner",

    # Architecture Templates
    "ArchTemplate",
    "get_template",
    "match_template",

    # Verification (lint, typecheck, test)
    "LintResult",
    "TestResult",
    "lint_and_fix",
    "typecheck_python",
    "run_tests",
    "verify_file",

    # Connectors (unified orchestration hub)
    "PredictionEngine",
    "PredictionResult",
    "format_prediction",
    "get_prediction_engine",
    "WorkflowEngine",
    "WorkflowResult",
    "format_workflow",
    "get_workflow_engine",
    "AgentMemoryStore",
    "get_memory_store",
    "run_full_bench",
    "run_finetune",
    "recall_create_bot",
    "recall_get_transcript",
    "discover_libraries",
    "diagnose_error",

    # Tools — Math (SymPy)
    "solve_equation",
    "simplify_expression",
    "differentiate",
    "integrate",
    "series_expand",
    "matrix_operations",
    "verify_numerically",

    # Tools — Browser
    "PageContent",
    "fetch_page",
    "fetch_documentation",
    "search_docs",

    # Tools — Data (Polars + DuckDB)
    "load_csv",
    "load_parquet",
    "query_sql",
    "profile_data",
    "aggregate",
    "describe",

    # Tools — Documents (Typst, Mermaid, Manim)
    "render_mermaid",
    "render_typst",
    "render_manim",
    "generate_mermaid_diagram",

    # Optimization (Latency)
    "SemanticCache",
    "ConnectionPool",
    "ProviderHealthMonitor",
    "StreamingOptimizer",
    "RequestPrefetcher",
    "LatencyOptimizer",
]