# Architecture

The package has a folder per layer. An arrow points from a layer to a layer it imports. The architecture tests in `tests/update_time/test_architecture.py` let a layer import only the layers ranked before it. Each layer, and each package below a layer, gets a diagram of its modules too. There, an arrow points from a module to another module that it imports, and a package below the layer is one node. Run `just architecture` to regenerate this document.

```mermaid
flowchart TD
  domain --> formats
  domain --> primitives
  formats --> primitives
  io --> domain
  io --> formats
  io --> primitives
  lock_files --> domain
  lock_files --> formats
  lock_files --> io
  lock_files --> manifests
  lock_files --> primitives
  manifests --> domain
  manifests --> formats
  manifests --> io
  manifests --> markers
  manifests --> primitives
  markers --> domain
  markers --> io
  markers --> primitives
  package_managers --> domain
  package_managers --> formats
  package_managers --> io
  package_managers --> lock_files
  package_managers --> manifests
  package_managers --> markers
  package_managers --> primitives
  package_managers --> sources
  references --> domain
  references --> formats
  references --> io
  references --> markers
  references --> primitives
  references --> sources
  sources --> domain
  sources --> formats
  sources --> io
  sources --> manifests
  sources --> primitives
  updaters --> domain
  updaters --> formats
  updaters --> io
  updaters --> lock_files
  updaters --> manifests
  updaters --> markers
  updaters --> package_managers
  updaters --> primitives
  updaters --> references
  updaters --> sources
```

## The `domain` layer

```mermaid
flowchart TD
  bound --> dependency
  bound --> image_tag
  bound --> version
  changelog --> name
  changelog --> version
  cooldown --> dependency
  cooldown --> release
  cooldown --> version
  dependency --> changelog
  dependency --> name
  dependency --> release
  dependency --> version
  dependency --> yank
  dependency_type --> file_type
  github_repository --> name
  image --> name
  image_tag --> dependency
  image_tag --> version
  marker --> bound
  marker --> version
  marker_policy --> marker
  marker_policy --> redundancy
  marker_policy --> reference
  project --> archival
  project --> name
  project --> release
  redundancy --> dependency
  redundancy --> marker
  redundancy --> reference
  redundancy --> source
  reference --> bound
  reference --> cooldown
  reference --> dependency
  reference --> marker
  reference --> name
  reference --> project
  reference --> staleness
  reference --> version
  reference --> vulnerability
  release --> version
  source --> bound
  source --> changelog
  source --> dependency
  source --> name
  source --> project
  source --> version
  source --> vulnerability
  source --> yank
  staleness --> project
  staleness --> release
  yank --> name
  yank --> version
```

## The `formats` layer

```mermaid
flowchart TD
  html
  inline_script_metadata
  json
  markdown
  restructured_text
  toml
  xml
  yaml
```

## The `io` layer

```mermaid
flowchart TD
  cli --> filesystem
  cli --> log
  fetch --> log
  file --> log
  filesystem --> log
  git --> filesystem
  git --> process
  log --> console
  network --> log
  process --> log
```

## The `lock_files` layer

```mermaid
flowchart TD
  bun_lock --> node_lock
  flat_lock --> python_lock
  package_lock_json --> node_lock
  pdm_lock --> flat_lock
  pnpm_lock_yaml --> node_lock
  poetry_lock --> flat_lock
  uv_lock --> python_lock
  yarn_lock --> node_lock
  compiled_requirements_txt
```

## The `manifests` layer

```mermaid
flowchart TD
  catalogs_yaml --> npm_declaration
  devcontainer_json --> image_reference
  dockerfile --> image_reference
  inline_script --> pyproject_config
  inline_script --> python_dependency_toml
  package_json --> npm_declaration
  pyproject_toml --> pyproject_config
  pyproject_toml --> python_dependency_toml
  pyproject_toml --> python_version
  python_dependency_toml --> pyproject_config
  requirements_txt_source --> pyproject_toml
  requirements_txt_source --> requirements_txt
  yaml_image --> image_reference
  circle_ci_config
  docker_compose
  github_workflow
  nvmrc
  pom_xml
  pre_commit_config
  sphinx_config
```

## The `markers` layer

```mermaid
flowchart TD
  parser
  report
```

## The `package_managers` layer

```mermaid
flowchart TD
  lock_update --> cooldown_arguments
  lock_update --> moved_versions
  lock_update --> python_marker_policy
  manager_cooldown --> configured_cooldown
  manager_cooldown --> cooldown_arguments
  node --> cooldown_arguments
  node --> manager_cooldown
  node --> configured_cooldown
  node --> manager_version
  node --> moved_versions
  pdm --> configured_cooldown
  pdm --> cooldown_arguments
  pdm --> lock_update
  pdm --> manager_cooldown
  pdm --> python_marker_policy
  pdm --> python_workspace
  pip_tools --> requirements_compiler
  poetry --> configured_cooldown
  poetry --> cooldown_arguments
  poetry --> lock_update
  poetry --> manager_cooldown
  python_manager_choice --> manager_version
  python_manager_choice --> pdm
  python_manager_choice --> python_marker_policy
  python_manager_choice --> uv
  requirements_compiler --> moved_versions
  requirements_txt_files --> manager_version
  requirements_txt_files --> pip_tools
  requirements_txt_files --> python_manager_choice
  requirements_txt_files --> requirements_compiler
  requirements_txt_files --> uv
  uv --> cooldown_arguments
  uv --> lock_update
  uv --> manager_version
  uv --> requirements_compiler
  uv --> python_workspace
  maven
```

## The `package_managers/maven` package

```mermaid
flowchart TD
  marker_policy --> versions_plugin
  reactor --> plugins
  reactor --> versions_plugin
  versions_plugin --> plugins
  versions_plugin --> version_range
```

## The `package_managers/node` package

```mermaid
flowchart TD
  bun --> package_manager
  manager_choice --> bun
  manager_choice --> npm
  manager_choice --> package_manager
  manager_choice --> pnpm
  manager_choice --> yarn
  npm --> list_output
  npm --> package_manager
  package_manager --> marker_policy
  package_manager --> project_update
  pnpm --> list_output
  pnpm --> package_manager
  pnpm_workspace --> manager_choice
  pnpm_workspace --> pnpm
  yarn --> package_manager
```

## The `package_managers/uv` package

```mermaid
flowchart TD
  lock --> uv
  lock --> workspace
  requirements_compiler --> uv
```

## The `primitives` layer

```mermaid
flowchart TD
  line --> location
  command
  digest
  environment
  iterables
  lookup
  text
  timestamp
```

## The `references` layer

```mermaid
flowchart TD
  delegated --> resolve
  delegated --> vulnerability
  file --> rewrite
  git_ref --> drift
  git_ref --> resolve
  rewrite --> drift
  rewrite --> match
  rewrite --> resolve
  vulnerability --> match
```

## The `sources` layer

```mermaid
flowchart TD
  jsdelivr --> npmjs
  maven_central --> github
  npmjs --> github
  oci --> docker_hub
  pypi --> github
  osv
```

## The `sources/github` package

```mermaid
flowchart TD
  changelog --> api
  changelog --> tags
  commits --> api
  project --> api
  project --> tags
  refs --> api
  refs --> commits
  refs --> tags
  tags --> api
  tags --> commits
  versions --> tags
```

## The `updaters` layer

```mermaid
flowchart TD
  update_pyproject_toml --> uv_pins
  update_python_inline_script_metadata --> uv_pins
  update
  update_container_images
  update_dockerfile_base_image
  update_github_action
  update_jsdelivr
  update_node_engine
  update_nvmrc
  update_package_json
  update_pom_xml
  update_pre_commit_config
  update_python_version_file
  update_requirements_txt
```
