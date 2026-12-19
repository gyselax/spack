# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

from spack_repo.builtin.packages.py_etils.package import PyEtils as BuiltinPyEtils

from spack.package import *


class PyEtils(BuiltinPyEtils):
    __doc__ = BuiltinPyEtils.__doc__

    # Needed by py-orbax-checkpoint@0.12:
    variant("epath-gcs", default=False, description="with epath Google Cloud Storage support")

    conflicts("~epath", when="+epath-gcs")

    depends_on("py-gcsfs", type=("build", "run"), when="+epath-gcs")
