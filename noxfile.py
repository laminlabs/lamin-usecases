import os
import shutil
from pathlib import Path

import nox
from laminci import convert_executable_md_files, upload_docs_artifact
from laminci.nox import build_docs, install_lamindb, run, run_pre_commit

nox.options.default_venv_backend = "none"

GROUPS = {}
GROUPS["atlases"] = [
    "arc-virtual-cell-atlas.ipynb",
    "hubmap.ipynb",
]
GROUPS["templates"] = [
    "pbmc3k.ipynb",
]
GROUPS["by_datatype"] = [
    "ehr.ipynb",
    "scrna.ipynb",
    "scrna2.ipynb",
    "scrna3.ipynb",
    "scrna4.ipynb",
    "scrna-dataloading.ipynb",
    "scrna-tiledbsoma.ipynb",
    "bulkrna.ipynb",
    "facs.ipynb",
    "facs2.ipynb",
    "facs3.ipynb",
    "facs4.ipynb",
    "multimodal.ipynb",
]
GROUPS["by_datatype_spatial"] = [
    "spatial.ipynb",
    "spatial2.ipynb",
    "spatial3.ipynb",
    "spatial4.ipynb",
]
GROUPS["by_datatype_sc_imaging"] = [
    "sc-imaging.ipynb",
    "sc-imaging2.ipynb",
    "sc-imaging3.ipynb",
    "sc-imaging4.ipynb",
]
GROUPS["by_registry"] = [
    "enrichr.ipynb",
    "celltypist.ipynb",
    "analysis-registries.ipynb",
    "rdf-sparql.ipynb",
]


IS_PR = os.getenv("GITHUB_EVENT_NAME") != "push"
# SpatialData.write() had a regression with ome-zarr>=0.14:
# https://github.com/scverse/spatialdata/issues/1090
# seems to be solved, unpinning for now
SPATIALDATA_OME_ZARR_CONSTRAINT = "ome-zarr"
# compatibility with anndata>=0.13.0
SPATIALDATA_CONSTRAINT = "spatialdata==0.8.0"
# umap-learn 0.6 keeps non-contiguous float32 knn distances (astype copy=False).
# Its numba kernel then rejects them, and scanpy 1.12.5 does not copy first:
# No conversion from array(float32, 2d, A) to array(float32, 2d, C) for 'knn_dists'.
# 0.5.12 copies into C order. scanpy 1.12.6 will allow 0.6 once it is on PyPI:
# https://github.com/scverse/scanpy/pull/4480
# scanpy 1.12.5 supports pynndescent 0.7, so that older pin is not required.
UMAP_CONSTRAINT = "umap-learn>=0.5.12,<0.6"
# PyTorch 2.16 removed torch.jit.interface. MONAI 1.6 still applies that
# decorator while importing networks, so `import monai` fails on 2.16:
# https://github.com/pytorch/pytorch/pull/203621
# https://github.com/Project-MONAI/MONAI/issues/8632
# MONAI 1.6 requires torch>=2.8. Drop the upper bound once MONAI imports on 2.16.
TORCH_CONSTRAINT = "torch>=2.8,<2.16"
SCANPY_GROUPS = {"templates", "by_datatype_spatial", "by_registry"}


@nox.session
def lint(session: nox.Session) -> None:
    run_pre_commit(session)


@nox.session
@nox.parametrize(
    "group",
    [
        "templates",
        "by_datatype",
        "by_datatype_spatial",
        "by_datatype_sc_imaging",
        "by_registry",
        "atlases",
        "docs",
    ],
)
def install(session, group):
    extras = ""
    match group:
        case "templates":
            run(session, "uv pip install --system scanpy[leiden]")
            run(session, "uv pip install --system scikit-misc")
        case "by_datatype":
            extras += "fcs,zarr_v2"
            run(
                session,
                "uv pip install --system dask[dataframe] mudata torch",
            )  # Dask is needed by datashader
            # pytometry pypi version calls np.in1d, removed in numpy 2.4
            run(
                session,
                "uv pip install --system git+https://github.com/scverse/pytometry",
            )
            run(
                session, "uv pip install --system tiledbsoma"
            )  # test TiledbsomaCatManager
            # Do not pin numpy<2. That pin was for fcsparser (pytometry#80);
            # readfcs 2 uses flowio. Downgrading numpy leaves pyarrow>=25
            # installed, which does not import and breaks parquet ontologies.
        case "by_registry":
            extras += "zarr_v2"
            run(
                session, "pip install celltypist"
            )  # uv pulls very old llvmlite for some reason
            run(session, "uv pip install --system gseapy>=1.2.1")
            run(session, "uv pip install --system rdflib")
        case "by_datatype_spatial":
            run(session, "uv pip install --system pyarrow==21.0.0")
            run(
                session,
                f"uv pip install --system pytorch-lightning {TORCH_CONSTRAINT} "
                f"{SPATIALDATA_CONSTRAINT} {SPATIALDATA_OME_ZARR_CONSTRAINT} "
                "spatialdata-plot squidpy>=1.6.2 scanpy[leiden] monai",
            )
        case "atlases":
            extras += "gcp"
        case "by_datatype_sc_imaging":
            # sc-imaging relies on spatialdata APIs that require zarr v3.
            # Do not install lamindb's zarr_v2 extra here.
            # if pyarrow is not pinned, we run into https://github.com/scverse/spatialdata/issues/1000
            run(session, "uv pip install --system pyarrow==21.0.0")
            run(
                session,
                "uv pip install --system spatialdata<=0.5.0 ome-zarr<0.14.0",
            )
            run(session, "uv pip install --system scportrait")
            run(session, "uv pip install --system cellpose<4")
        case "docs":
            extras += ""
    run(
        session, "uv pip install --system ipywidgets"
    )  # needed to silence the jupyter warning
    run(session, "uv pip install --system .[dev]")
    branch = "main" if IS_PR else "release"
    extras = "full" if extras == "" else "full," + extras
    # numcodecs<0.16 (required by zarr<3) has no Python 3.14 wheel. Its bundled
    # c-blosc does `typedef _Bool bool`, which GCC 15 rejects because C23 makes
    # `bool` a keyword. Ubuntu 24.04 still defaults to C17 and compiles it.
    # install_lamindb does not take an env, so set it on the process.
    if "zarr_v2" in extras:
        cflags = os.environ.get("CFLAGS", "")
        if "-std=" not in cflags:
            os.environ["CFLAGS"] = f"{cflags} -std=gnu17".strip()
    install_lamindb(session, branch=branch, extras=extras)
    if group in SCANPY_GROUPS:
        run(session, f"uv pip install --system {UMAP_CONSTRAINT}")
    # Re-apply after install_lamindb so a later dependency cannot upgrade torch.
    if group == "by_datatype_spatial":
        run(session, f"uv pip install --system {TORCH_CONSTRAINT}")


@nox.session
@nox.parametrize(
    "group",
    [
        "templates",
        "by_datatype",
        "by_datatype_spatial",
        "by_datatype_sc_imaging",
        "by_registry",
        "atlases",
    ],
)
def build(session, group):
    convert_executable_md_files()
    run(session, f"pytest -s ./tests/test_notebooks.py::test_{group}")

    # move artifacts into right place
    target_dir = Path(f"./docs_{group}")
    target_dir.mkdir(exist_ok=True)
    for filename in GROUPS[group]:
        shutil.copy(Path("docs") / filename, target_dir / filename)


@nox.session
def docs(session):
    # Fresh CI checkout still has the source .md files. Convert (and delete)
    # them before recovering executed notebooks so Sphinx does not see both.
    convert_executable_md_files()
    # move artifacts into right place
    for group in [
        "templates",
        "by_datatype",
        "by_datatype_spatial",
        "by_datatype_sc_imaging",
        "by_registry",
        "atlases",
    ]:
        for path in Path(f"./docs_{group}").glob("*"):
            path.rename(f"./docs/{path.name}")
    run(session, "lamin init --storage ./docsbuild --modules bionty")
    build_docs(session, strict=True)
    run(session, "lamin disconnect --here")
    upload_docs_artifact()
