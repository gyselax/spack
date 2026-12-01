# Copyright Spack Project Developers. See COPYRIGHT file for details.                                                                                                                                                                                                                                                                                                                                                        
#                                                                                                                                                                                                                                                                                                                                                                                                                            
# SPDX-License-Identifier: (Apache-2.0 OR MIT)                                                                                                                                                                                                                                                                                                                                                                               

from spack_repo.builtin.build_systems.python import PythonPackage

from spack.package import *


class PyOrbaxCheckpoint(PythonPackage):
    """Orbax includes a checkpointing library oriented towards JAX users, supporting a variety                                                                                                                                                                                                                                                                                                                               
    of different features required by different frameworks, including asynchronous checkpointing                                                                                                                                                                                                                                                                                                                             
    various types, and various storage formats. We aim to provide a highly customizable and                                                                                                                                                                                                                                                                                                                                  
    composable API which maximizes flexibility for diverse use cases.                                                                                                                                                                                                                                                                                                                                                        
    """

    homepage = "https://github.com/google/orbax"
    pypi = "orbax_checkpoint/orbax_checkpoint-0.5.3.tar.gz"

    license("Apache-2.0")

    version("0.12.13", sha256="82cb943f0ccf900baa6cdd5c9d4bcdb5734ee8bc8da8c853df9e815b86cde81b")
    version("0.5.3", sha256="1572904cbbfe8513927e0d80f80b730e0ef2f680332d3c2810d8443532938b45")

    # 0.12.13 builds with an in-tree backend wrapping flit_core. The sdist ships                                                                                                                                                                                                                                                                                                                                             
    # the generated checkpoint_operation_pb2.py, so grpcio-tools is not needed:                                                                                                                                                                                                                                                                                                                                              
    # do not add it, or it would regenerate the module with an older protoc.                                                                                                                                                                                                                                                                                                                                                 
    depends_on("py-flit-core@3.5:3", type="build")

    with default_args(type=("build", "run")):
        depends_on("python@3.9:")
        depends_on("python@3.11:", when="@0.12:")

        depends_on("py-absl-py")
        depends_on("py-etils+epath+epy")
        depends_on("py-etils@1.15: +epath-gcs", when="@0.12:")
        depends_on("py-typing-extensions")
        depends_on("py-msgpack")
        depends_on("py-jax@0.4.9:")
        depends_on("py-jax@0.6:", when="@0.12:")
        depends_on("py-jaxlib", when="@:0.5")
        depends_on("py-numpy")
        depends_on("py-pyyaml")
        depends_on("py-tensorstore@0.1.51:")
        depends_on("py-tensorstore@0.1.84:", when="@0.12:")
        depends_on("py-protobuf")
        # The shipped *_pb2.py was generated by protoc 33 and checks the runtime version                                                                                                                                                                                                                                                                                                                                     
        depends_on("py-protobuf@6.33.5:", when="@0.12:")
        depends_on("py-nest-asyncio", when="@:0.5")

        with when("@0.12:"):
            depends_on("py-prometheus-client@0.20:")
            depends_on("py-aiofiles")
            depends_on("py-humanize")
            depends_on("py-simplejson@3.16:")
            depends_on("py-uvloop")
            depends_on("py-psutil")
