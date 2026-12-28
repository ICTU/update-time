# Architecture

The package has a folder per layer. An arrow points from a layer to a layer it imports. The architecture tests in `tests/update_time/test_architecture.py` let a layer import only the layers ranked before it. Each layer, and each package below a layer, gets a diagram of its modules too. There, an arrow points from a module to another module that it imports, and a nested package is one node. Run `just architecture` to regenerate this document.

```mermaid
flowchart TD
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
  manifests --> primitives
  package_managers --> domain
  package_managers --> formats
  package_managers --> io
  package_managers --> lock_files
  package_managers --> manifests
  package_managers --> primitives
  package_managers --> references
  package_managers --> sources
  references --> domain
  references --> io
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
  updaters --> manifests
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
  image_tag --> release
  image_tag --> version
  marker --> bound
  marker --> version
  marker_parser --> bound
  marker_parser --> marker
  marker_parser --> vulnerability
  marker_policy --> marker
  marker_policy --> redundancy
  marker_policy --> reference
  project --> archival
  project --> dependency
  project --> release
  project --> staleness
  redundancy --> bound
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
  source --> project
  source --> vulnerability
  source --> yank
```

## The `formats` layer

```mermaid
flowchart TD
  changelog --> html
  changelog --> markdown
  changelog --> restructured_text
  inline_script_metadata
  json
  parse_error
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
  circle_ci_config --> yaml_image
  devcontainer_json --> image_reference
  docker_compose --> yaml_image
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
  github_workflow
  nvmrc
  pom_xml
  pre_commit_config
  sphinx_config
```

## The `package_managers` layer

```mermaid
flowchart TD
  manager_cooldown --> manager_settings
  node --> manager_cooldown
  node --> manager_settings
  node --> manager_version
  node --> moved_versions
  python --> manager_cooldown
  python --> manager_version
  python --> moved_versions
  python --> manager_settings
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
  package_manager --> workspace
  pnpm --> list_output
  pnpm --> package_manager
  pnpm_workspace --> manager_choice
  pnpm_workspace --> package_manager
  pnpm_workspace --> pnpm
  yarn --> package_manager
```

## The `package_managers/python` package

```mermaid
flowchart TD
  lock_update --> marker_policy
  lock_update --> moved_versions
  manager_choice --> lock_update
  manager_choice --> marker_policy
  manager_choice --> pdm
  manager_choice --> poetry
  manager_choice --> uv
  pdm --> lock_update
  pdm --> marker_policy
  pdm --> pin_cutoff
  pip_tools --> requirements_compiler
  poetry --> lock_update
  poetry --> pin_cutoff
  requirements_compiler --> moved_versions
  requirements_compiler --> pin_cutoff
  requirements_txt_files --> manager_choice
  requirements_txt_files --> pip_tools
  requirements_txt_files --> requirements_compiler
  requirements_txt_files --> uv
  uv --> lock_update
  uv --> marker_policy
  uv --> pin_cutoff
  uv --> requirements_compiler
```

## The `package_managers/python/uv` package

```mermaid
flowchart TD
  lock --> cooldown
  lock --> workspace
  requirements_compiler --> cooldown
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
  path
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
  git_ref --> marker_report
  git_ref --> match
  git_ref --> resolve
  git_ref --> vulnerability
  resolve --> marker_report
  rewrite --> drift
  rewrite --> marker_report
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
  oci --> github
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
  update_nvmrc --> runtime_version_files
  update_pyproject_toml --> python_dependency_checks
  update_python_inline_script_metadata --> python_dependency_checks
  update_python_version_file --> runtime_version_files
  update
  update_container_images
  update_dockerfile_base_image
  update_github_action
  update_jsdelivr
  update_node_engine
  update_package_json
  update_pom_xml
  update_pre_commit_config
  update_requirements_txt
```
